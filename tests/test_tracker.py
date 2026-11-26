"""The application tracker: one record per company and job, follow-ups on time."""
from __future__ import annotations

import json
import sys
import urllib.parse
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.tracker import (  # noqa: E402
    FOLLOW_UP_DAYS, MAX_FOLLOW_UPS, Tracker, follow_up_body, follow_up_mailto,
)

CADOLES = {"siren": "535115729", "name": "CADOLES", "city": "DIJON",
           "email": "contact@cadoles.com", "website": "https://www.cadoles.com"}
GUFO = {"siren": "880095609", "name": "CAFFE GUFO (CAFFE GUFO)", "city": "DIJON",
        "email": "contact@caffegufo.fr", "website": "https://caffegufo.fr"}


def test_an_application_is_stored_and_read_back(tmp_path):
    path = tmp_path / "a.json"
    item = Tracker(path).record(CADOLES, "data scientist", "Madame, Monsieur, ...",
                                when=date(2026, 11, 2), personalised=True)
    again = Tracker(path).all()
    assert again == [item]
    assert item["status"] == "envoyée" and item["sent"] == "2026-11-02"
    assert item["personalised"] is True and item["history"][0]["note"] == "lettre personnalisée"


def test_sending_twice_is_one_application_with_two_history_lines(tmp_path):
    tracker = Tracker(tmp_path / "a.json")
    tracker.record(CADOLES, "data scientist", when=date(2026, 11, 2))
    tracker.record(CADOLES, "Data Scientist", when=date(2026, 11, 3))
    assert len(tracker.all()) == 1
    item = tracker.all()[0]
    assert item["sent"] == "2026-11-02" and len(item["history"]) == 2


def test_the_same_company_for_another_job_is_another_application(tmp_path):
    tracker = Tracker(tmp_path / "a.json")
    tracker.record(CADOLES, "data scientist")
    tracker.record(CADOLES, "développeur")
    assert len(tracker.all()) == 2


def test_a_follow_up_falls_due_after_the_delay_and_not_before(tmp_path):
    tracker = Tracker(tmp_path / "a.json")
    item = tracker.record(CADOLES, "data scientist", when=date(2026, 11, 2))
    assert tracker.due(date(2026, 11, 2 + FOLLOW_UP_DAYS - 1)) == []
    assert [i["id"] for i in tracker.due(date(2026, 11, 2 + FOLLOW_UP_DAYS))] == [item["id"]]


def test_a_follow_up_restarts_the_clock_and_stops_after_the_maximum(tmp_path):
    tracker = Tracker(tmp_path / "a.json")
    key = tracker.record(CADOLES, "data scientist", when=date(2026, 11, 1))["id"]
    tracker.update(key, "relancée", when=date(2026, 11, 12))
    assert tracker.due(date(2026, 11, 20)) == []                 # clock restarted
    assert len(tracker.due(date(2026, 11, 22))) == 1
    for _ in range(MAX_FOLLOW_UPS - 1):
        tracker.update(key, "relancée", when=date(2026, 11, 22))
    assert tracker.due(date(2027, 1, 1)) == []                   # enough chasing


def test_an_answer_ends_the_follow_ups(tmp_path):
    tracker = Tracker(tmp_path / "a.json")
    key = tracker.record(GUFO, "cuisinier", when=date(2026, 11, 1))["id"]
    tracker.update(key, "entretien", "jeudi 10 h", when=date(2026, 11, 5))
    assert tracker.due(date(2026, 12, 31)) == []
    assert tracker.all()[0]["history"][-1] == {"date": "2026-11-05", "status": "entretien",
                                               "note": "jeudi 10 h"}


def test_unknown_statuses_and_applications_are_refused(tmp_path):
    tracker = Tracker(tmp_path / "a.json")
    key = tracker.record(CADOLES, "data scientist")["id"]
    with pytest.raises(ValueError):
        tracker.update(key, "embauché demain")
    with pytest.raises(KeyError):
        tracker.update("nope", "refus")


def test_summary_counts_answers(tmp_path):
    tracker = Tracker(tmp_path / "a.json")
    a = tracker.record(CADOLES, "data scientist", when=date(2026, 11, 1))["id"]
    tracker.record(GUFO, "cuisinier", when=date(2026, 11, 1))
    tracker.update(a, "refus")
    summary = tracker.summary(date(2026, 11, 30))
    assert summary["total"] == 2 and summary["answered"] == 1 and summary["answer_rate"] == 0.5
    assert summary["by_status"]["refus"] == 1 and summary["due"] == 1


def test_a_damaged_file_is_kept_aside_not_overwritten(tmp_path):
    path = tmp_path / "a.json"
    path.write_text('{"half": ', encoding="utf-8")
    tracker = Tracker(path)
    assert tracker.all() == []
    assert (tmp_path / "a.damaged.json").read_text(encoding="utf-8") == '{"half": '


def test_the_file_is_never_left_half_written(tmp_path):
    path = tmp_path / "a.json"
    Tracker(path).record(CADOLES, "data scientist")
    assert not (tmp_path / "a.tmp").exists()
    json.loads(path.read_text(encoding="utf-8"))


def test_the_follow_up_names_the_date_and_job_and_goes_to_the_company(tmp_path):
    item = Tracker(tmp_path / "a.json").record(CADOLES, "data scientist", when=date(2026, 11, 2))
    assert "02/11/2026" in follow_up_body(item) and "data scientist" in follow_up_body(item)
    link = follow_up_mailto(item)
    assert link.startswith("mailto:contact@cadoles.com?")
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)["subject"][0].startswith("Relance")
