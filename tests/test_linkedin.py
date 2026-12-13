"""Sign in with LinkedIn: LinkedIn is simulated, the platform's side is real."""
from __future__ import annotations

import urllib.parse

import pytest
from fastapi.testclient import TestClient

from backend import linkedin, main


class Answer:
    def __init__(self, status, data=None, content=b""):
        self.status_code, self.data, self.content = status, data, content

    def json(self):
        return self.data


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("LINKEDIN_CLIENT_ID", "client-id-de-test")
    monkeypatch.setenv("LINKEDIN_CLIENT_SECRET", "secret-de-test")
    monkeypatch.setenv("PUBLIC_URL", "http://localhost:8000")


def fake_linkedin(monkeypatch, info):
    monkeypatch.setattr(linkedin, "profile", lambda code, post=None, get=None: info if code == "bon-code" else
                        (_ for _ in ()).throw(linkedin.LinkedInError("code refusé")))
    monkeypatch.setattr(linkedin, "photo_of", lambda url, get=None: "data:image/jpeg;base64,/9j/" if url else "")


def start(client):
    answer = client.get("/api/auth/linkedin?suite=/cv", follow_redirects=False)
    assert answer.status_code == 302
    query = urllib.parse.parse_qs(urllib.parse.urlparse(answer.headers["location"]).query)
    assert query["client_id"] == ["client-id-de-test"] and query["scope"] == ["openid profile email"]
    assert query["redirect_uri"] == ["http://localhost:8000/api/auth/linkedin/callback"]
    return query["state"][0]


def test_the_button_only_shows_when_linkedin_is_set_up(mongo, monkeypatch):
    monkeypatch.delenv("LINKEDIN_CLIENT_ID", raising=False)
    client = TestClient(main.app)
    assert client.get("/api/auth/providers").json() == {"linkedin": False}
    assert client.get("/api/auth/linkedin", follow_redirects=False).status_code == 404


def test_a_new_student_signs_up_with_linkedin_and_their_cv_gets_name_and_photo(mongo, monkeypatch, configured):
    fake_linkedin(monkeypatch, {"sub": "abc", "name": "Sam Exemple", "given_name": "Sam", "email": "Sam@Exemple.fr",
                                "email_verified": True, "picture": "https://media.licdn.com/photo.jpg"})
    client = TestClient(main.app)
    state = start(client)
    back = client.get(f"/api/auth/linkedin/callback?code=bon-code&state={state}", follow_redirects=False)
    assert back.status_code == 302 and back.headers["location"] == "/cv"
    me = client.get("/api/me").json()
    assert me["email"] == "sam@exemple.fr" and me["linkedin"] and me["has_photo"] and me["name"] == "Sam"
    cv = client.post("/api/resumes", json={"start": "talk", "title": "Mon CV"}).json()
    assert cv["data"]["header"]["full_name"] == "Sam Exemple" and cv["data"]["header"]["email"] == "sam@exemple.fr"
    # no password: signing in with one never works for this account
    assert client.post("/api/auth/login", json={"email": "sam@exemple.fr", "password": ""}).status_code in (401, 422)


def test_an_existing_account_is_linked_not_duplicated(mongo, monkeypatch, configured):
    client = TestClient(main.app)
    client.post("/api/auth/register", json={"email": "ali@test.fr", "password": "un-mot-de-passe-long"})
    client.post("/api/auth/logout")
    fake_linkedin(monkeypatch, {"sub": "x1", "name": "Ali Test", "email": "ali@test.fr", "email_verified": True})
    state = start(client)
    client.get(f"/api/auth/linkedin/callback?code=bon-code&state={state}", follow_redirects=False)
    assert client.get("/api/me").json()["linkedin"] is True
    from backend.accounts import database
    assert database().users.count_documents({"email": "ali@test.fr"}) == 1
    # the password still works too
    assert client.post("/api/auth/login", json={"email": "ali@test.fr", "password": "un-mot-de-passe-long"}).status_code == 200


def test_a_forged_answer_or_a_refusal_opens_no_session(mongo, monkeypatch, configured):
    fake_linkedin(monkeypatch, {"sub": "abc", "email": "sam@exemple.fr", "email_verified": True})
    client = TestClient(main.app)
    start(client)
    forged = client.get("/api/auth/linkedin/callback?code=bon-code&state=pas-le-bon", follow_redirects=False)
    assert forged.headers["location"] == "/connexion?erreur=linkedin"
    assert client.get("/api/me").status_code == 401
    refused = client.get("/api/auth/linkedin/callback?error=user_cancelled_login", follow_redirects=False)
    assert refused.headers["location"] == "/connexion?erreur=linkedin"
    unverified = linkedin.account_for
    with pytest.raises(linkedin.LinkedInError):
        unverified({"email": "x@y.fr", "email_verified": False})


def test_the_return_address_cannot_send_the_student_elsewhere():
    assert main._safe_next("https://ailleurs.example/piege") == "/profil"
    assert main._safe_next("//ailleurs.example") == "/profil"
    assert main._safe_next("/entreprises") == "/entreprises"
