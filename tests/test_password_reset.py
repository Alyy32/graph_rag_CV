"""Password reset by a 6-digit code sent by e-mail."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import auth, main, mailer

PASSWORD = "ancien-mot-de-passe"
NEW = "nouveau-mot-de-passe-2"


@pytest.fixture
def sent(monkeypatch):
    """Captures the e-mails the platform would send."""
    outbox = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, **kw: outbox.append((to, subject, text)) or {"sent": True})
    return outbox


def account(email="reset@test.fr"):
    client = TestClient(main.app)
    client.post("/api/auth/register", json={"email": email, "password": PASSWORD, "name": "Reset"})
    return client


def code_in(outbox) -> str:
    return re.search(r"\n\s+(\d{6})\n", outbox[-1][2]).group(1)


def test_the_code_is_mailed_and_sets_a_new_password(mongo, sent):
    client = account()
    assert client.post("/api/auth/forgot", json={"email": "reset@test.fr"}).json() == {"ok": True}
    assert sent and sent[-1][0] == "reset@test.fr" and "https://" not in sent[-1][2] and "/reinitialiser" not in sent[-1][2]
    answer = TestClient(main.app).post("/api/auth/reset", json={"email": "reset@test.fr", "code": code_in(sent), "password": NEW})
    assert answer.status_code == 200
    assert TestClient(main.app).post("/api/auth/login", json={"email": "reset@test.fr", "password": NEW}).status_code == 200
    assert TestClient(main.app).post("/api/auth/login", json={"email": "reset@test.fr", "password": PASSWORD}).status_code == 401


def test_a_code_works_once(mongo, sent):
    account()
    TestClient(main.app).post("/api/auth/forgot", json={"email": "reset@test.fr"})
    code = code_in(sent)
    body = {"email": "reset@test.fr", "code": code, "password": NEW}
    assert TestClient(main.app).post("/api/auth/reset", json=body).status_code == 200
    assert TestClient(main.app).post("/api/auth/reset", json=body).status_code == 400


def test_a_wrong_code_counts_and_burns_the_code_after_five_tries(mongo, sent):
    account()
    TestClient(main.app).post("/api/auth/forgot", json={"email": "reset@test.fr"})
    real = code_in(sent)
    wrong = "000000" if real != "000000" else "111111"
    client = TestClient(main.app)
    for _ in range(auth.RESET_TRIES):
        assert client.post("/api/auth/reset", json={"email": "reset@test.fr", "code": wrong, "password": NEW}).status_code == 400
    # even the right code no longer works
    assert client.post("/api/auth/reset", json={"email": "reset@test.fr", "code": real, "password": NEW}).status_code == 400


def test_an_expired_code_is_refused(mongo, sent):
    account()
    TestClient(main.app).post("/api/auth/forgot", json={"email": "reset@test.fr"})
    code = code_in(sent)
    mongo.password_resets.update_many({}, {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)}})
    assert TestClient(main.app).post("/api/auth/reset", json={"email": "reset@test.fr", "code": code,
                                                              "password": NEW}).status_code == 400


def test_a_new_code_replaces_the_old_one(mongo, sent):
    account()
    client = TestClient(main.app)
    client.post("/api/auth/forgot", json={"email": "reset@test.fr"})
    first = code_in(sent)
    client.post("/api/auth/forgot", json={"email": "reset@test.fr"})
    second = code_in(sent)
    if first != second:
        assert client.post("/api/auth/reset", json={"email": "reset@test.fr", "code": first, "password": NEW}).status_code == 400
    assert client.post("/api/auth/reset", json={"email": "reset@test.fr", "code": second, "password": NEW}).status_code == 200


def test_an_unknown_address_gets_the_same_answer_and_no_mail(mongo, sent):
    client = TestClient(main.app)
    assert client.post("/api/auth/forgot", json={"email": "nobody@test.fr"}).json() == {"ok": True}
    assert sent == []


def test_the_reset_ends_the_other_sessions(mongo, sent):
    client = account()
    other = TestClient(main.app)
    other.post("/api/auth/login", json={"email": "reset@test.fr", "password": PASSWORD})
    assert other.get("/api/me").status_code == 200
    TestClient(main.app).post("/api/auth/forgot", json={"email": "reset@test.fr"})
    TestClient(main.app).post("/api/auth/reset", json={"email": "reset@test.fr", "code": code_in(sent), "password": NEW})
    assert other.get("/api/me").status_code == 401
    assert client.get("/api/me").status_code == 401
