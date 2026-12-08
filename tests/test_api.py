"""The HTTP API: validation, jobs, the tracker -- without loading any model."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["WARM_UP"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from backend import main, services  # noqa: E402
from backend.jobs import Jobs  # noqa: E402

CADOLES = {"siren": "535115729", "name": "CADOLES", "city": "DIJON",
           "email": "contact@cadoles.com", "website": "https://www.cadoles.com"}


@pytest.fixture
def client(mongo, monkeypatch):
    """A logged-in student, on a throwaway database (see conftest.py)."""
    monkeypatch.setattr(main, "jobs", Jobs())
    test_client = TestClient(main.app)
    response = test_client.post("/api/auth/register", json={
        "email": "etudiant@test.fr", "password": "un-mot-de-passe-long", "name": "Étudiant"})
    assert response.status_code == 200, response.text
    return test_client


def wait(client, job_id, seconds=5):
    deadline = time.time() + seconds
    while time.time() < deadline:
        body = client.get(f"/api/jobs/{job_id}").json()
        if body["status"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_a_job_reports_progress_then_its_result(client, monkeypatch):
    def fake(report, cv_text, target_job, target_uri=None):
        report({"step": "lecture"}, {"skills": ["python"]})
        return {"skills": ["python"], "target": target_job}

    monkeypatch.setattr(services, "skills_report", fake)
    started = client.post("/api/skills", json={"cv_text": "Python", "target_job": "data"}).json()
    assert started["status"] in ("running", "done") and started["kind"] == "skills"
    done = wait(client, started["id"])
    assert done["status"] == "done" and done["result"] == {"skills": ["python"], "target": "data"}
    assert done["progress"]["step"] == "lecture" and done["partial"] == {"skills": ["python"]}


def test_a_failing_job_returns_its_error_not_a_crash(client, monkeypatch):
    def broken(report, cv_text, question):
        raise RuntimeError("le modèle local n'est pas joignable")

    monkeypatch.setattr(services, "ask_advisor", broken)
    started = client.post("/api/advisor", json={"cv_text": "x", "question": "Que me manque-t-il ?"})
    done = wait(client, started.json()["id"])
    assert done["status"] == "error" and "joignable" in done["error"]


def test_an_unknown_job_is_404(client):
    assert client.get("/api/jobs/nope").status_code == 404


def test_requests_without_a_cv_are_refused(client):
    assert client.post("/api/skills", json={"cv_text": "  "}).status_code == 422
    response = client.post("/api/letters", json={"cv_text": "", "company": CADOLES,
                                                 "target_job": "data scientist"})
    assert response.status_code == 422


def test_a_letter_needs_a_published_address(client):
    response = client.post("/api/letters", json={"cv_text": "Python", "target_job": "data",
                                                 "company": CADOLES | {"email": ""}})
    assert response.status_code == 422


def test_only_pdfs_are_read(client):
    response = client.post("/api/cv/pdf", files={"file": ("cv.pdf", b"hello", "application/pdf")})
    assert response.status_code == 415


def test_the_tracker_round_trip(client):
    created = client.post("/api/applications", json={
        "company": CADOLES, "target_job": "data scientist",
        "letter": "Madame, Monsieur, ...", "personalised": True}).json()
    assert created["status"] == "envoyée" and created["display_name"] == "CADOLES"
    assert created["official_page"].endswith("535115729") and created["due"] is False
    key = created["id"]

    changed = client.patch(f"/api/applications/{key}", json={"status": "entretien",
                                                              "note": "jeudi 10 h"}).json()
    assert changed["status"] == "entretien" and changed["follow_up_mailto"] is None

    listing = client.get("/api/applications").json()
    assert listing["summary"]["total"] == 1 and listing["summary"]["answered"] == 1
    assert client.patch(f"/api/applications/{key}", json={"status": "embauché"}).status_code == 422
    assert client.patch("/api/applications/nope", json={"status": "refus"}).status_code == 404
    assert client.delete(f"/api/applications/{key}").json() == {"ok": True}
    assert client.get("/api/applications").json()["items"] == []


def test_a_follow_up_is_recorded(client):
    key = client.post("/api/applications", json={"company": CADOLES,
                                                  "target_job": "data scientist"}).json()["id"]
    item = client.post(f"/api/applications/{key}/follow-up").json()
    assert item["status"] == "relancée" and item["follow_ups"] == 1
    assert client.post("/api/applications/nope/follow-up").status_code == 404


def test_feedback_is_stored_without_the_cv(client, tmp_path, monkeypatch):
    from src.cv_pipeline import feedback
    path = tmp_path / "feedback.jsonl"
    original = feedback.record
    monkeypatch.setattr(feedback, "record", lambda *a, **k: original(*a, **k, path=path))
    response = client.post("/api/feedback", json={
        "tab": "entreprises", "useful": True, "comment": "bien",
        "context": {"target_job": "data", "cv": "MARIE DUBOIS 06 12 34 56 78"}})
    assert response.json() == {"ok": True}
    assert "MARIE" not in path.read_text(encoding="utf-8")
    assert client.post("/api/feedback", json={"tab": "linkedin", "useful": True}).status_code == 422


def test_metrics_are_served(client):
    body = client.get("/api/metrics").json()
    assert body["sections"] and body["architecture"]


def test_a_target_naming_no_job_is_refused_before_any_search(client):
    """« stage PFE » resolved to `stage technician` and sent the crawl to theatres."""
    for text in ("stage PFE", "stage", "alternance"):
        response = client.post("/api/companies/search", json={"target_job": text})
        assert response.status_code == 422 and "quel métier" in response.json()["detail"]
    assert client.post("/api/skills", json={"cv_text": "Python", "target_job": "stage PFE"}).status_code == 422


def test_a_chosen_occupation_skips_the_text(client, monkeypatch):
    seen = {}

    def fake(report, target_job, departement, cv_text, target_uri, user=None):
        seen.update(target_job=target_job, target_uri=target_uri)
        return {"companies": []}

    monkeypatch.setattr(services, "search_companies", fake)
    job = client.post("/api/companies/search", json={
        "target_job": "stage PFE", "target_uri": "http://data.europa.eu/esco/occupation/x"}).json()
    wait(client, job["id"])
    assert seen["target_uri"].endswith("/x")


def test_the_objective_is_read_from_pasted_text(client):
    body = client.post("/api/cv/objective", json={"cv_text":
        "Étudiant en génie énergétique, à la recherche d'un stage de 6 mois en efficacité énergétique."}).json()
    assert body["objective"]["job"] == "efficacité énergétique"
    assert body["objective"]["studies"].startswith("génie énergétique")
    assert client.post("/api/cv/objective", json={"cv_text": "Python, SQL"}).json()["objective"] is None


def test_offer_search_refuses_a_target_without_a_job_and_runs_as_a_job(client, monkeypatch):
    assert client.post("/api/offers/search", json={"target_job": "stage PFE"}).status_code == 422
    monkeypatch.setattr(services, "search_offers",
                        lambda report, job, dep, uri: {"offers": [], "stats": {"kept": 0}, "job": job, "dep": dep})
    done = wait(client, client.post("/api/offers/search",
                                    json={"target_job": "stage génie énergétique", "departement": "21"}).json()["id"])
    assert done["result"]["job"] == "stage génie énergétique" and done["result"]["dep"] == "21"


def test_an_offer_without_siren_can_be_tracked_by_its_link(client):
    item = client.post("/api/applications", json={
        "company": {"name": "ENERGIA", "website": "https://candidat.francetravail.fr/offres/recherche/detail/1"},
        "target_job": "génie énergétique"}).json()
    assert item["name"] == "ENERGIA"
