"""Student feedback: stored safely, read back robustly, summarized honestly."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.feedback import load, record, summarize  # noqa: E402


def test_a_verdict_is_stored_and_read_back(tmp_path):
    path = tmp_path / "f.jsonl"
    record("entreprises", True, "les entreprises sont bien à Dijon",
           {"target_job": "data scientist", "departement": "21", "companies_shown": 20}, path)
    rows = load(path)
    assert len(rows) == 1
    assert rows[0]["useful"] is True
    assert rows[0]["context"] == {"target_job": "data scientist", "departement": "21",
                                  "companies_shown": 20}


def test_the_cv_is_never_stored_whatever_the_caller_passes(tmp_path):
    path = tmp_path / "f.jsonl"
    record("conseiller", False, "", {"question": "q", "cv": "MARIE DUBOIS, 06 12 34 56 78",
                                     "email": "marie@example.com"}, path)
    stored = path.read_text(encoding="utf-8")
    assert "MARIE" not in stored and "marie@example.com" not in stored
    assert load(path)[0]["context"] == {"question": "q"}


def test_long_text_is_cut(tmp_path):
    path = tmp_path / "f.jsonl"
    row = record("conseiller", True, "x" * 5000, {"question": "y" * 5000}, path)
    assert len(row["comment"]) == 500 and len(row["context"]["question"]) == 500


def test_an_unknown_tab_is_refused(tmp_path):
    with pytest.raises(ValueError):
        record("linkedin", True, path=tmp_path / "f.jsonl")


def test_a_corrupt_line_does_not_lose_the_others(tmp_path):
    path = tmp_path / "f.jsonl"
    record("conseiller", True, path=path)
    with path.open("a", encoding="utf-8") as stream:
        stream.write('{"tab": "conseiller", "useful": tr\n')     # a write cut short
    record("conseiller", False, path=path)
    assert [r["useful"] for r in load(path)] == [True, False]


def test_summary_counts_per_tab(tmp_path):
    path = tmp_path / "f.jsonl"
    for useful in (True, True, False):
        record("entreprises", useful, path=path)
    record("conseiller", True, "clair", {"target_job": "infirmière"}, path)
    summary = summarize(load(path))
    assert summary["entreprises"]["votes"] == 3 and summary["entreprises"]["useful"] == 2
    assert summary["entreprises"]["share_useful"] == pytest.approx(0.667, abs=1e-3)
    assert summary["conseiller"]["comments"][0]["comment"] == "clair"
    assert summary["competences"]["votes"] == 0 and summary["competences"]["share_useful"] is None
    assert summary["total"]["votes"] == 4


def test_the_wilson_interval_is_wide_at_small_n():
    spec = importlib.util.spec_from_file_location("sf", ROOT / "scripts" / "summarize_feedback.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    low, high = module.wilson(8, 10)
    assert low < 0.5 < 0.8 < high < 1.0        # 8 of 10 does not prove "most students"
    assert module.wilson(0, 0) is None
