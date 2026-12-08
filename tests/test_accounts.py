"""Accounts, sessions, per-account data and the admin dashboard (throwaway MongoDB)."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend import auth, main
from backend.jobs import Jobs

CADOLES = {"siren": "535115729", "name": "CADOLES", "city": "DIJON",
           "email": "contact@cadoles.com", "website": "https://www.cadoles.com"}
PASSWORD = "un-mot-de-passe-long"


def signup(email, password=PASSWORD, **extra):
    client = TestClient(main.app)
    response = client.post("/api/auth/register", json={"email": email, "password": password, **extra})
    return client, response


@pytest.fixture
def fresh_jobs(monkeypatch):
    monkeypatch.setattr(main, "jobs", Jobs())


# ------------------------------------------------------------------ passwords
def test_a_password_is_never_stored_and_checks_in_constant_form(mongo):
    client, response = signup("ali@test.fr")
    assert response.status_code == 200 and response.json()["role"] == "student"
    stored = mongo.users.find_one({"email": "ali@test.fr"})["password"]
    assert PASSWORD not in stored and stored.startswith("scrypt$")
    assert auth.verify_password(PASSWORD, stored) and not auth.verify_password("autre-chose", stored)
    assert "password" not in response.json()


def test_the_session_cookie_cannot_be_read_by_the_page(mongo):
    _, response = signup("ali@test.fr")
    cookie = response.headers["set-cookie"].lower()
    assert "og_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    token = response.cookies.get("og_session")
    assert mongo.sessions.find_one({"token_hash": {"$exists": True}})["token_hash"] != token


def test_bad_sign_ups_are_refused(mongo):
    assert signup("pas-une-adresse")[1].status_code == 400
    assert signup("ali@test.fr", "court")[1].status_code == 400
    assert signup("ali@test.fr", "password")[1].status_code == 400
    assert signup("ali@test.fr")[1].status_code == 200
    assert signup("ALI@test.fr")[1].status_code == 409          # same address, any case


# ------------------------------------------------------------------- sessions
def test_login_logout_and_protected_routes(mongo):
    signup("ali@test.fr")
    client = TestClient(main.app)
    assert client.get("/api/applications").status_code == 401
    assert client.get("/api/health").status_code == 200        # open
    assert client.post("/api/auth/login", json={"email": "ali@test.fr", "password": "faux-mot-de-passe"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "Ali@Test.fr", "password": PASSWORD}).status_code == 200
    assert client.get("/api/me").json()["email"] == "ali@test.fr"
    assert mongo.users.find_one({"email": "ali@test.fr"})["last_login"] is not None
    client.post("/api/auth/logout")
    assert client.get("/api/me").status_code == 401
    assert mongo.sessions.count_documents({}) == 1             # only the sign-up session is left


def test_repeated_wrong_passwords_lock_the_address(mongo):
    signup("ali@test.fr")
    client = TestClient(main.app)
    for _ in range(auth.MAX_FAILURES):
        assert client.post("/api/auth/login", json={"email": "ali@test.fr", "password": "x" * 9}).status_code == 401
    locked = client.post("/api/auth/login", json={"email": "ali@test.fr", "password": PASSWORD})
    assert locked.status_code == 429


# ----------------------------------------------------------- per-account data
def test_each_student_sees_only_their_applications(mongo):
    ali, _ = signup("ali@test.fr")
    sara, _ = signup("sara@test.fr")
    ali.post("/api/applications", json={"company": CADOLES, "target_job": "data scientist"})
    assert len(ali.get("/api/applications").json()["items"]) == 1
    assert sara.get("/api/applications").json()["items"] == []
    key = ali.get("/api/applications").json()["items"][0]["id"]
    assert sara.patch(f"/api/applications/{key}", json={"status": "refus"}).status_code == 404


def test_an_offer_key_with_dots_is_stored(mongo):
    ali, _ = signup("ali@test.fr")
    item = ali.post("/api/applications", json={"company": {"name": "X", "email": "rh@x.fr"},
                                               "target_job": "data scientist"}).json()
    assert ali.patch(f"/api/applications/{item['id']}", json={"status": "entretien"}).json()["status"] == "entretien"


def test_a_job_can_be_read_only_by_its_owner(mongo, fresh_jobs, monkeypatch):
    from backend import services
    monkeypatch.setattr(services, "ask_advisor", lambda report, cv, q: {"answer": "ok"})
    ali, _ = signup("ali@test.fr")
    sara, _ = signup("sara@test.fr")
    job = ali.post("/api/advisor", json={"cv_text": "Python", "question": "Que me manque-t-il ?"}).json()
    time.sleep(0.05)
    assert ali.get(f"/api/jobs/{job['id']}").status_code == 200
    assert sara.get(f"/api/jobs/{job['id']}").status_code == 404


def test_the_cv_is_kept_only_when_the_student_says_so(mongo):
    ali, _ = signup("ali@test.fr")
    ali.put("/api/me/profile", json={"target_job": "data scientist", "cv_text": "MON CV"})
    assert "cv_text" not in (mongo.profiles.find_one({}) or {})
    assert ali.get("/api/me/profile").json() == {"target_job": "data scientist"}

    ali.put("/api/me/profile", json={"cv_text": "MON CV", "keep_cv": True})
    assert mongo.profiles.find_one({})["cv_text"] == "MON CV"
    assert ali.get("/api/me/profile").json()["cv_text"] == "MON CV"

    ali.put("/api/me/profile", json={"keep_cv": False})        # opting out deletes it
    assert "cv_text" not in mongo.profiles.find_one({})


def test_deleting_the_account_deletes_everything(mongo):
    ali, _ = signup("ali@test.fr", keep_cv=True)
    ali.put("/api/me/profile", json={"cv_text": "MON CV"})
    ali.post("/api/applications", json={"company": CADOLES, "target_job": "data scientist"})
    assert ali.delete("/api/me").json() == {"ok": True}
    for collection in ("users", "sessions", "profiles", "applications", "events"):
        assert mongo[collection].count_documents({}) == 0, collection


# --------------------------------------------------------------------- admin
def test_activity_is_logged_without_personal_text(mongo, fresh_jobs, monkeypatch):
    from backend import services
    monkeypatch.setattr(services, "skills_report", lambda report, cv, job, uri=None: {})
    ali, _ = signup("ali@test.fr")
    ali.post("/api/skills", json={"cv_text": "MARIE DUBOIS 06 12 34 56 78", "target_job": "data scientist"})
    events = list(mongo.events.find())
    assert {e["type"] for e in events} == {"register", "skills"}
    assert "MARIE" not in str(events)


def test_students_cannot_open_the_admin_routes(mongo):
    ali, _ = signup("ali@test.fr")
    assert ali.get("/api/admin/overview").status_code == 403
    assert ali.get("/api/admin/events").status_code == 403


def test_the_admin_sees_the_platform(mongo, monkeypatch):
    from backend import services
    monkeypatch.setattr(services, "health", lambda: {"graph": {"backend": "neo4j"}})
    ali, _ = signup("ali@test.fr")
    ali.post("/api/applications", json={"company": CADOLES, "target_job": "data scientist"})
    key = ali.get("/api/applications").json()["items"][0]["id"]
    ali.patch(f"/api/applications/{key}", json={"status": "entretien"})
    admin, response = signup("admin@test.fr")                 # listed in ADMIN_EMAILS
    assert response.json()["role"] == "admin"

    overview = admin.get("/api/admin/overview").json()
    assert overview["users"]["total"] == 2 and overview["users"]["admins"] == 1
    assert overview["applications"]["total"] == 1 and overview["applications"]["answer_rate"] == 1.0
    assert sum(d["count"] for d in overview["activity"]["per_day"]) >= 4
    assert {p["email"] for p in overview["people"]} == {"ali@test.fr", "admin@test.fr"}
    assert "password" not in str(overview)
    feed = admin.get("/api/admin/events").json()["events"]
    assert feed[0]["user"] in ("ali@test.fr", "admin@test.fr") and feed[0]["label"]


def test_the_admin_manages_roles_and_accounts_but_not_their_own(mongo):
    signup("ali@test.fr")
    admin, _ = signup("admin@test.fr")
    people = {p["email"]: p["id"] for p in admin.get("/api/admin/overview").json()["people"]}
    assert admin.patch(f"/api/admin/users/{people['ali@test.fr']}", json={"role": "admin"}).status_code == 200
    assert admin.patch(f"/api/admin/users/{people['admin@test.fr']}", json={"role": "student"}).status_code == 422
    assert admin.delete(f"/api/admin/users/{people['admin@test.fr']}").status_code == 422
    assert admin.delete(f"/api/admin/users/{people['ali@test.fr']}").json() == {"ok": True}
    assert admin.delete("/api/admin/users/not-an-id").status_code == 404
    assert mongo.users.count_documents({}) == 1


# ------------------------------------------------ companies already shown
def test_each_account_keeps_its_own_list_of_companies_already_shown(mongo):
    from backend import accounts, services
    signup("ali@test.fr"); signup("sara@test.fr")
    ali, sara = (mongo.users.find_one({"email": e}) for e in ("ali@test.fr", "sara@test.fr"))
    accounts.save_shown(ali, {"535115729": "https://www.cadoles.com"})
    assert accounts.get_shown(ali) == {"535115729": "https://www.cadoles.com"}
    assert accounts.get_shown(sara) == {}                # a new account sees every company
    accounts.save_shown(sara, {"123456789": ""})
    services.reset_companies(ali)                        # resetting one list leaves the other
    assert accounts.get_shown(ali) == {} and accounts.get_shown(sara) == {"123456789": ""}
    accounts.delete_account(sara["_id"])
    assert mongo.shown.count_documents({}) == 0


def test_a_pasted_cv_gives_its_job_titles_too(mongo, monkeypatch):
    from backend import services
    monkeypatch.setattr(services, "titles_of", lambda text: ["Développeur web"])
    client, _ = signup("ali@test.fr")
    body = client.post("/api/cv/objective", json={"cv_text": "Expériences\nDéveloppeur web"}).json()
    assert body["titles"] == ["Développeur web"] and "objective" in body
