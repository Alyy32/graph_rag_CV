"""Mon compte: the name, the password, and the profile photo that goes into the CVs."""
from __future__ import annotations

import io

from fastapi.testclient import TestClient

from backend import main

PASSWORD = "un-mot-de-passe-long"


def signup(email="eve@test.fr"):
    client = TestClient(main.app)
    assert client.post("/api/auth/register", json={"email": email, "password": PASSWORD}).status_code == 200
    return client


def jpeg(color=(200, 80, 20)) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (500, 400), color).save(out, "JPEG")
    return out.getvalue()


def photo_of(client, resume_id):
    return client.get(f"/api/resumes/{resume_id}").json()["data"]["header"]["photo"]


def test_the_name_can_be_changed(mongo):
    client = signup()
    assert client.patch("/api/me", json={"name": "Ève Martin"}).json()["name"] == "Ève Martin"
    assert client.get("/api/me").json()["name"] == "Ève Martin"


def test_a_new_password_needs_the_current_one_and_closes_the_other_sessions(mongo):
    client = signup()
    other = TestClient(main.app)
    other.post("/api/auth/login", json={"email": "eve@test.fr", "password": PASSWORD})
    assert other.get("/api/me").status_code == 200
    bad = client.post("/api/me/password", json={"current": "faux", "new": "nouveau-mot-de-passe"})
    assert bad.status_code == 401
    assert client.post("/api/me/password", json={"current": PASSWORD, "new": "nouveau-mot-de-passe"}).status_code == 200
    assert client.get("/api/me").status_code == 200                 # this session stays
    assert other.get("/api/me").status_code == 401                  # the others end
    assert TestClient(main.app).post("/api/auth/login", json={"email": "eve@test.fr",
                                                              "password": "nouveau-mot-de-passe"}).status_code == 200


def test_the_profile_photo_goes_into_the_cvs_but_not_over_a_chosen_one(mongo):
    client = signup()
    plain = client.post("/api/resumes", json={"start": "blank", "title": "Sans photo"}).json()["id"]
    chosen = client.post("/api/resumes", json={"start": "blank", "title": "Photo choisie"}).json()["id"]
    own = client.post("/api/resumes/photo", files={"file": ("a.jpg", jpeg((10, 10, 200)), "image/jpeg")}).json()["photo"]
    cv = client.get(f"/api/resumes/{chosen}").json()
    cv["data"]["header"]["photo"] = own
    client.put(f"/api/resumes/{chosen}", json={"data": cv["data"]})

    answer = client.put("/api/me/photo", files={"file": ("me.jpg", jpeg(), "image/jpeg")}).json()
    profile = answer["photo"]
    assert profile.startswith("data:image/jpeg;base64,") and answer["resumes_updated"] == 1
    assert client.get("/api/me").json()["has_photo"] is True
    assert photo_of(client, plain) == profile and photo_of(client, chosen) == own

    new = client.post("/api/resumes", json={"start": "blank", "title": "Nouveau"}).json()["id"]
    assert photo_of(client, new) == profile                         # a new CV starts with it

    assert client.post("/api/me/photo/everywhere").json()["resumes_updated"] >= 1
    assert photo_of(client, chosen) == profile                      # "in every CV" replaces a chosen one

    assert client.delete("/api/me/photo").json()["resumes_updated"] == 3
    assert photo_of(client, plain) == "" and client.get("/api/me").json()["has_photo"] is False


def test_a_file_that_is_not_an_image_is_refused(mongo):
    client = signup()
    answer = client.put("/api/me/photo", files={"file": ("x.jpg", b"pas une image", "image/jpeg")})
    assert answer.status_code == 422
