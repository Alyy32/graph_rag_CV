"""The CV builder: one recommended format, the format controller, several CVs per account."""
from __future__ import annotations

import base64
import copy

import pytest
from fastapi.testclient import TestClient

from backend import main
from src.cv_pipeline.resume import SAMPLE, check, normalize, page_count, render_checked, render_pdf

PASSWORD = "un-mot-de-passe-long"


# -------------------------------------------------------------- normalise
def test_text_is_tidied_the_same_way_for_every_cv():
    r = normalize({"header": {"full_name": "  Camille   Martin "},
                   "experience": [{"role": "Stagiaire", "dates": "juillet 2026 - aujourd'hui",
                                   "bullets": ["- analyse des ventes", "", "• Tableau de bord."]}]})
    e = r["experience"][0]
    assert r["header"]["full_name"] == "Camille Martin"
    assert e["dates"] == "juil. 2026 – présent"
    assert e["bullets"] == ["Analyse des ventes.", "Tableau de bord."]
    assert set(r) >= {"header", "profile", "skills", "experience", "projects", "education", "extras"}


def test_a_line_that_starts_in_bold_keeps_its_bold():
    r = normalize({"experience": [{"bullets": ["**modélisation** de la base", "* **API** REST"]}]})
    assert r["experience"][0]["bullets"] == ["**Modélisation** de la base.", "**API** REST."]


def test_unknown_fields_never_reach_the_template():
    r = normalize({"layout": "two columns", "header": {"full_name": "A", "font": "Comic Sans"}})
    assert r["layout"] == {"spacing": "auto"} and "font" not in r["header"]


# ------------------------------------------------------- format controller
def test_the_example_respects_the_format():
    pdf, issues = render_checked(SAMPLE)
    assert pdf.startswith(b"%PDF") and page_count(pdf) == 1
    assert issues == []


def test_broken_rules_are_reported_with_where_they_are():
    cv = copy.deepcopy(SAMPLE)
    cv["header"]["email"] = "pas-une-adresse"
    cv["experience"][0]["bullets"] = ["Une ligne.", "Deux.", "Trois.", "Quatre.", "x" * 200]
    cv["experience"][0]["dates"] = "summer 2026"
    cv["skills"] = [{"category": f"C{i}", "items": "a"} for i in range(7)]
    where = {(i["level"], i["where"]) for i in check(cv)}
    assert ("error", "header.email") in where
    assert ("warning", "experience.0.bullets") in where           # 5 lines, 3 at most
    assert ("warning", "experience.0.bullets.4") in where         # too long
    assert ("warning", "experience.0.dates") in where
    assert ("warning", "skills") in where


def test_a_cv_longer_than_one_page_is_an_error():
    cv = copy.deepcopy(SAMPLE)
    cv["experience"] = cv["experience"] * 12
    pdf, issues = render_checked(cv)
    assert page_count(pdf) > 1
    assert any(i["where"] == "pages" and i["level"] == "error" for i in issues)


def test_markup_characters_are_printed_not_interpreted():
    cv = copy.deepcopy(SAMPLE)
    cv["profile"] = "C# et C++, #hashtag, $50, <balise>, [crochets], _souligné_ et @pseudo"
    assert render_pdf(cv).startswith(b"%PDF")


# ------------------------------------------------------- several CVs (API)
def signup(email):
    client = TestClient(main.app)
    assert client.post("/api/auth/register", json={"email": email, "password": PASSWORD}).status_code == 200
    return client


def test_a_student_keeps_several_cvs_and_only_sees_their_own(mongo):
    ali, sara = signup("ali@test.fr"), signup("sara@test.fr")
    first = ali.post("/api/resumes", json={"start": "sample", "title": "Data"}).json()
    copy_ = ali.post("/api/resumes", json={"start": "copy", "copy_of": first["id"]}).json()
    blank = ali.post("/api/resumes", json={"start": "blank", "title": "Backend"}).json()
    assert copy_["title"] == "Data (copie)" and copy_["data"] == first["data"]
    assert blank["data"]["experience"] == []
    assert len(ali.get("/api/resumes").json()["resumes"]) == 3
    assert sara.get("/api/resumes").json()["resumes"] == []
    assert sara.get(f"/api/resumes/{first['id']}").status_code == 404     # not hers
    assert sara.delete(f"/api/resumes/{first['id']}").status_code == 404


def test_a_cv_is_saved_normalised_and_deleted(mongo):
    client = signup("ali@test.fr")
    cv = client.post("/api/resumes", json={"start": "sample"}).json()
    data = cv["data"]
    data["experience"][0]["bullets"] = ["- nouvelle ligne"]
    saved = client.put(f"/api/resumes/{cv['id']}", json={"title": "Version 2", "data": data}).json()
    assert saved["title"] == "Version 2" and saved["data"]["experience"][0]["bullets"] == ["Nouvelle ligne."]
    assert client.delete(f"/api/resumes/{cv['id']}").json() == {"ok": True}
    assert client.get("/api/resumes").json()["resumes"] == []


def test_the_preview_returns_the_pdf_and_the_report(mongo):
    client = signup("ali@test.fr")
    body = client.post("/api/resumes/render", json={"data": SAMPLE}).json()
    assert base64.b64decode(body["pdf"]).startswith(b"%PDF")
    assert body["pages"] == 1 and body["issues"] == []


def test_there_is_a_limit_per_student(mongo, monkeypatch):
    from backend import accounts
    monkeypatch.setattr(accounts, "MAX_RESUMES", 2)
    client = signup("ali@test.fr")
    for _ in range(2):
        assert client.post("/api/resumes", json={"start": "blank"}).status_code == 200
    assert client.post("/api/resumes", json={"start": "blank"}).status_code == 409


def test_deleting_the_account_deletes_its_cvs(mongo):
    client = signup("ali@test.fr")
    client.post("/api/resumes", json={"start": "sample"})
    assert mongo.resumes.count_documents({}) == 1
    client.request("DELETE", "/api/me", json={"password": PASSWORD})
    assert mongo.resumes.count_documents({}) == 0


# ------------------------------------------------------------- auto spacing
def test_a_short_cv_breathes_and_a_long_one_is_tightened_to_one_page():
    from src.cv_pipeline.resume import SPACINGS, fit
    _, airy = fit(SAMPLE)
    assert airy == SPACINGS[0]                                     # half a page: the most air
    long_cv = copy.deepcopy(SAMPLE)
    long_cv["experience"] = long_cv["experience"] * 5
    long_cv["projects"] = long_cv["projects"] * 4
    pdf, tight = fit(long_cv)
    assert tight < 1.0 and page_count(pdf) == 1                    # tightened, still one page


def test_a_list_where_text_is_expected_is_joined_not_printed_as_a_list():
    r = normalize({"skills": [{"category": "Données", "items": ["Python", "Pandas"]}]})
    assert r["skills"][0]["items"] == "Python, Pandas"


def _image_bytes(size=(600, 800), fmt="PNG") -> bytes:
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, (40, 120, 200)).save(out, fmt)
    return out.getvalue()


def test_a_photo_is_cropped_square_and_printed_in_the_header():
    import base64
    import io
    from PIL import Image
    from src.cv_pipeline.resume import PHOTO_SIDE, photo_data_url, render_all
    url = photo_data_url(_image_bytes())
    image = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert image.size == (PHOTO_SIDE, PHOTO_SIDE) and image.format == "JPEG"
    cv = copy.deepcopy(SAMPLE)
    cv["header"]["photo"] = url
    assert normalize(cv)["header"]["photo"] == url
    with_photo, without = render_all(cv), render_all(SAMPLE)
    assert with_photo["pages"] == 1 and b"/Subtype/Image" in with_photo["pdf"] and b"/Subtype/Image" not in without["pdf"]


def test_anything_but_a_photo_made_by_the_platform_is_dropped():
    from src.cv_pipeline.resume import photo_data_url
    for bad in ("https://exemple.fr/moi.jpg", "data:image/jpeg;base64,PHN2Zz4=", "data:image/svg+xml;base64,AAAA"):
        assert normalize({"header": {"photo": bad}})["header"]["photo"] == ""
    with pytest.raises(ValueError):
        photo_data_url(b"%PDF-1.7 pas une image")


def test_the_photo_upload_returns_the_light_square_version(mongo):
    client = signup("ali@test.fr")
    photo = client.post("/api/resumes/photo", files={"file": ("moi.png", _image_bytes(), "image/png")}).json()["photo"]
    assert photo.startswith("data:image/jpeg;base64,")
    cv = client.post("/api/resumes", json={"start": "sample"}).json()
    data = {**SAMPLE, "header": {**SAMPLE["header"], "photo": photo}}
    saved = client.put(f"/api/resumes/{cv['id']}", json={"title": "Avec photo", "data": data}).json()
    assert saved["data"]["header"]["photo"] == photo
    assert client.post("/api/resumes/photo", files={"file": ("x.pdf", b"%PDF-1.7", "application/pdf")}).status_code == 415
