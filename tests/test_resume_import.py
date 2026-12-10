"""Filling a CV from an existing CV, a LinkedIn export or GitHub -- without adding anything."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main
from src.cv_pipeline.resume_import import Source, from_github, from_linkedin, from_text, merge

# A made-up LinkedIn data export, built here (archives are not versioned).
EXPORT_FILES = {
    "Profile.csv": 'First Name,Last Name,Maiden Name,Address,Birth Date,Headline,Summary,Industry,Zip Code,'
                   'Geo Location,Twitter Handles,Websites,Instant Messengers\n'
                   'Camille,Martin,,,,"Étudiante ingénieure en informatique | Data et IA","Passionnée de données, '
                   'j\'ai analysé des ventes en stage.",Software,,"Dijon, France",,,\n',
    "Positions.csv": 'Company Name,Title,Description,Location,Started On,Finished On\n'
                     'Entreprise Exemple,Stagiaire data,"J\'ai nettoyé et analysé 50 000 commandes avec Pandas. '
                     'J\'ai créé un tableau de bord des ventes avec Power BI.","Lyon, France",Jun 2026,Aug 2026\n'
                     'Association Exemple,Développeuse bénévole,"Site web de l\'association en Angular, '
                     'mis en ligne avec Docker.",Dijon,Jan 2025,\n',
    "Education.csv": "School Name,Start Date,End Date,Notes,Degree Name,Activities\n"
                     "École d'ingénieurs Exemple,2024,2027,,Cycle ingénieur en informatique,\n",
    "Skills.csv": "Name\nPython\nSQL\nPandas\nPower BI\nAngular\nDocker\nCommunication\n",
    "Languages.csv": "Name,Proficiency\nFrench,Native or bilingual proficiency\n"
                     "English,Professional working proficiency\n",
    "Email Addresses.csv": "Email Address,Confirmed,Primary,Updated On\ncamille.martin@exemple.fr,Yes,Yes,1/1/26\n",
    "Connections.csv": "Notes:\nWhen exporting your connection data...\n\nFirst Name,Last Name,URL\n",
}


class _Export:
    @staticmethod
    def read_bytes() -> bytes:
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, text in EXPORT_FILES.items():
                archive.writestr(name, text)
        return buffer.getvalue()


EXPORT = _Export()
CV_TEXT = """Camille Martin
Étudiante ingénieure en informatique – Data et IA
Dijon, France · camille.martin@exemple.fr
Stagiaire data – Entreprise Exemple, Lyon (juin 2026 - août 2026)
J'ai nettoyé et analysé 50 000 commandes avec Pandas. J'ai créé un tableau de bord des ventes avec Power BI.
Compétences : Python, SQL, Pandas, Power BI"""


class FakeModel:
    """Answers from a script; records what it was asked."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []
        self._format, self.think, self.model = None, None, "fake"

    def generate(self, system, user):
        self.asked.append(user)
        reply = self.replies.pop(0)
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)

    def available(self):
        return True


# ------------------------------------------------------------- source check
def test_a_line_must_keep_the_sources_numbers_and_names():
    source = Source(CV_TEXT)
    assert source.supported("Nettoyage et analyse de **50 000 commandes** avec **Pandas**.")
    assert not source.supported("Nettoyage et analyse de **80 000 commandes** avec Pandas.")   # number
    assert not source.supported("Création d'un tableau de bord des ventes avec Tableau et Kubernetes.")  # names
    assert not source.supported("Encadrement d'une équipe de six développeurs en méthode agile.")       # meaning


class FakeEncoder:
    """Two meanings: anything about forks, anything else."""

    def encode(self, texts, **_):
        import numpy as np
        return np.array([[1.0, 0.0] if ("fork" in t.lower()) else [0.0, 1.0] for t in texts])


def test_across_languages_a_line_is_checked_by_meaning():
    source = Source("This repository shows how to fork a repository on GitHub.", FakeEncoder())
    assert source.supported("Démonstration du processus de **fork** d'un dépôt sur GitHub.")
    assert not source.supported("Optimisation des performances d'une application à fort trafic.")


# ------------------------------------------------------------------- text
def test_an_existing_cv_is_sorted_and_what_it_does_not_say_is_dropped():
    model = FakeModel({
        "header": {"full_name": "Camille Martin", "title": "Étudiante ingénieure en informatique",
                   "email": "camille.martin@exemple.fr", "phone": "07 11 22 33 44"},
        "skills": [{"category": "Données", "items": "Python, SQL, Kubernetes"}],
        "experience": [{"role": "Stagiaire data", "organization": "Entreprise Exemple", "dates": "juin – août 2026",
                        "bullets": ["Nettoyage et analyse de **50 000 commandes** avec **Pandas**.",
                                    "Gestion d'un budget de **200 000 €** pour la direction."]}],
        "education": []})
    cv, dropped = from_text(CV_TEXT, model)
    assert cv["header"]["full_name"] == "Camille Martin"
    assert cv["header"]["phone"] == ""                                    # not in the CV
    assert cv["skills"][0]["items"] == "Python, SQL"                      # Kubernetes was invented
    assert cv["experience"][0]["bullets"] == ["Nettoyage et analyse de **50 000 commandes** avec **Pandas**."]
    assert {d["text"] for d in dropped} >= {"Kubernetes", "07 11 22 33 44",
                                            "Gestion d'un budget de **200 000 €** pour la direction."}


def test_an_unreadable_reply_is_an_error_not_an_empty_cv():
    with pytest.raises(ValueError):
        from_text(CV_TEXT, FakeModel("je ne sais pas"))


# --------------------------------------------------------------- LinkedIn
def test_a_linkedin_export_is_read_by_code_without_a_model():
    cv, dropped = from_linkedin(EXPORT.read_bytes(), reasoner=None)
    h = cv["header"]
    assert h["full_name"] == "Camille Martin" and h["email"] == "camille.martin@exemple.fr"
    assert h["title"] == "Étudiante ingénieure en informatique" and h["specialty"] == "Data et IA"
    first = cv["experience"][0]
    assert (first["role"], first["organization"], first["dates"]) == ("Stagiaire data", "Entreprise Exemple",
                                                                       "juin – août 2026")
    assert cv["experience"][1]["dates"] == "janv. 2025 – présent"         # no end date: still there
    assert cv["extras"][0]["text"] == "Français (langue maternelle) · Anglais (professionnel)"
    assert dropped == []


def test_the_model_groups_skills_only_by_their_number():
    model = FakeModel({"bullets": [{"id": 1, "lines": ["Nettoyage de **50 000 commandes** avec Pandas."]}],
                       "skill_groups": [{"category": "Données", "items": [[1, 2, 3, 4]]},     # nested: accepted
                                        {"category": "Inventé", "items": [99]}],             # no such skill
                       "profile": ""})
    cv, _ = from_linkedin(EXPORT.read_bytes(), reasoner=model)
    groups = {s["category"]: s["items"] for s in cv["skills"]}
    assert groups["Données"] == "Python, SQL, Pandas, Power BI"
    assert "Inventé" not in groups and groups["Autres compétences"] == "Angular, Docker, Communication"
    assert cv["experience"][0]["bullets"] == ["Nettoyage de **50 000 commandes** avec Pandas."]


def test_a_file_that_is_not_an_export_is_refused():
    with pytest.raises(ValueError):
        from_linkedin(b"PK\x03\x04 pas une vraie archive")


# ----------------------------------------------------------------- GitHub
REPOS = [
    {"name": "mri-classifier", "description": "Classify brain MRI scans with a CNN, served by FastAPI.",
     "language": "Python", "stargazers_count": 3, "fork": False, "created_at": "2025-03-01", "pushed_at": "2025-06-01"},
    {"name": "someone-elses-lib", "description": "A fork.", "language": "C", "fork": True},
    {"name": "notes", "description": "", "language": "Markdown", "stargazers_count": 0, "fork": False,
     "created_at": "2024-01-01", "pushed_at": "2024-01-02"},
]


def fake_github(url, raw=False):
    if url.endswith("/readme"):
        if "mri" in url:
            return "# MRI\n![badge](x.svg)\nA CNN trained on 3 000 scans."
        raise OSError("no readme")
    return REPOS


def test_public_repositories_become_projects_and_languages_become_skills():
    cv, _ = from_github("camille-dev", reasoner=None, fetch=fake_github)
    titles = [p["title"] for p in cv["projects"]]
    assert titles[0] == "Mri classifier" and "Someone elses lib" not in titles     # forks are not the student's
    assert cv["projects"][0]["dates"] == "2025" and cv["projects"][0]["tag"] == "Python"
    assert cv["header"]["links"] == [{"label": "GitHub : camille-dev", "url": "https://github.com/camille-dev"}]
    assert cv["skills"] == [{"category": "Langages", "items": "Python, Markdown"}]


def test_an_invalid_username_never_reaches_github():
    called = []
    with pytest.raises(ValueError):
        from_github("../../etc", fetch=lambda *a, **k: called.append(a))
    assert called == []


# ------------------------------------------------------------------ merge
def test_an_import_adds_to_a_cv_without_overwriting_it():
    base = {"header": {"full_name": "Camille Martin", "title": "Mon titre"},
            "skills": [{"category": "Langages", "items": "Python"}],
            "projects": [{"title": "Mri classifier", "bullets": ["Ma version."]}]}
    extra, _ = from_github("camille-dev", fetch=fake_github)
    out = merge(base, extra)
    assert out["header"]["title"] == "Mon titre"
    assert out["projects"][0]["bullets"] == ["Ma version."] and len(out["projects"]) == 2
    assert out["skills"] == [{"category": "Langages", "items": "Python, Markdown"}]


# -------------------------------------------------------------------- API
def test_the_linkedin_import_runs_as_a_job_for_its_owner(mongo, monkeypatch):
    from backend import runtime
    from src.cv_pipeline.reasoner import Reasoner
    monkeypatch.setattr(Reasoner, "available", lambda self: False)          # no network in tests
    monkeypatch.setattr(runtime, "extractor", lambda: (_ for _ in ()).throw(RuntimeError("no models")))
    client = TestClient(main.app)
    client.post("/api/auth/register", json={"email": "ali@test.fr", "password": "un-mot-de-passe-long"})
    job = client.post("/api/resumes/import/linkedin",
                      files={"file": ("export.zip", EXPORT.read_bytes(), "application/zip")}).json()
    for _ in range(50):
        state = client.get(f"/api/jobs/{job['id']}").json()
        if state["status"] != "running":
            break
        time.sleep(0.1)
    assert state["status"] == "done", state
    assert state["result"]["data"]["header"]["full_name"] == "Camille Martin"
    other = TestClient(main.app)
    other.post("/api/auth/register", json={"email": "sara@test.fr", "password": "un-mot-de-passe-long"})
    assert other.get(f"/api/jobs/{job['id']}").status_code == 404             # not hers
    assert client.post("/api/resumes/import/linkedin",
                       files={"file": ("cv.pdf", b"%PDF-1.7", "application/pdf")}).status_code == 415


# ------------------------------------------------------------ mixed sources
def test_the_same_internship_from_two_sources_is_kept_once_and_completed():
    from_pdf = {"experience": [{"role": "Stagiaire data", "organization": "Entreprise Exemple",
                                "dates": "juin – août 2026", "bullets": ["Ma ligne, écrite par moi."]}],
                "skills": [{"category": "Données", "items": "Python, SQL"}]}
    from_li = {"header": {"email": "camille.martin@exemple.fr"},
               "experience": [{"role": "Data intern", "organization": "ENTREPRISE EXEMPLE SAS", "place": "Lyon",
                               "dates": "juin – août 2026", "bullets": ["Une autre version."]},
                              {"role": "Développeuse bénévole", "organization": "Association Exemple",
                               "dates": "2025 – présent"}],
               "skills": [{"category": "Autres compétences", "items": "python, Docker"}]}
    out = merge(from_pdf, from_li)
    first = out["experience"][0]
    assert len(out["experience"]) == 2                                   # same internship once, plus the new one
    assert first["bullets"] == ["Ma ligne, écrite par moi."] and first["place"] == "Lyon"   # completed, not replaced
    assert out["header"]["email"] == "camille.martin@exemple.fr"
    assert out["skills"] == [{"category": "Données", "items": "Python, SQL"},
                             {"category": "Autres compétences", "items": "Docker"}]  # python already listed


def test_all_sources_at_once_and_one_failing_source_does_not_block_the_others(mongo, monkeypatch):
    from backend import runtime
    from src.cv_pipeline import resume_import
    from src.cv_pipeline.reasoner import Reasoner
    monkeypatch.setattr(Reasoner, "available", lambda self: False)
    monkeypatch.setattr(runtime, "extractor", lambda: (_ for _ in ()).throw(RuntimeError("no models")))
    monkeypatch.setattr(resume_import, "_get", fake_github)
    client = TestClient(main.app)
    client.post("/api/auth/register", json={"email": "ali@test.fr", "password": "un-mot-de-passe-long"})
    job = client.post("/api/resumes/import/mix", data={"github": "camille-dev", "text": ""}, files=[
        ("pdfs", ("scanne.pdf", b"%PDF-1.7 rien de lisible", "application/pdf")),
        ("linkedin", ("export.zip", EXPORT.read_bytes(), "application/zip"))]).json()
    for _ in range(50):
        state = client.get(f"/api/jobs/{job['id']}").json()
        if state["status"] != "running":
            break
        time.sleep(0.1)
    assert state["status"] == "done", state
    result = state["result"]
    assert result["sources"] == ["LinkedIn", "GitHub camille-dev"]
    assert [p["source"] for p in result["problems"]] == ["scanne"]          # unreadable PDF, reported
    cv = result["data"]
    assert cv["header"]["full_name"] == "Camille Martin"                    # from LinkedIn
    assert {p["title"] for p in cv["projects"]} >= {"Mri classifier"}        # from GitHub
    assert {link["label"] for link in cv["header"]["links"]} == {"LinkedIn", "GitHub : camille-dev"}
    assert client.post("/api/resumes/import/mix", data={"github": "", "text": ""}).status_code == 422


def test_languages_leave_the_skills_and_small_categories_are_folded():
    from src.cv_pipeline.resume_import import tidy_skills
    cv = {"skills": [{"category": "Données", "items": "Python, SQL, Pandas"},
                     {"category": "Langues", "items": "Français, Anglais B2"},
                     {"category": "Web", "items": "Angular, HTML"},
                     {"category": "Outils", "items": "Git, Docker"},
                     {"category": "Cloud", "items": "AWS"},
                     {"category": "Transverses", "items": "Communication"},
                     {"category": "Visualisation", "items": "Power BI"}]}
    out = tidy_skills(cv)
    assert len(out["skills"]) == 5 and "Langues" not in {s["category"] for s in out["skills"]}
    assert out["extras"] == [{"label": "Langues", "text": "Français · Anglais B2"}]
    every = ", ".join(s["items"] for s in out["skills"])
    for skill in ("Python", "AWS", "Communication", "Power BI", "Docker"):
        assert skill in every                                              # nothing lost, only regrouped


# ------------------------------------------------------ LinkedIn profile PDF
def test_a_linkedin_profile_pdf_is_read_column_by_column_without_its_footer():
    from backend.services import _pdf_text
    from src.cv_pipeline.resume_import import _rejoin_url, is_linkedin_pdf
    from tests.linkedin_like import linkedin_pdf
    text = _pdf_text(linkedin_pdf())
    assert "Page 1 of 1" not in text and is_linkedin_pdf(text)
    assert text.index("PostgreSQL") < text.index("Camille Martin") < text.index("Expérience")  # sidebar, then main
    assert "linkedin.com/in/camille-martin-exemple" in _rejoin_url(text)


def test_a_linkedin_pdf_gets_its_link_and_french_language_levels():
    from src.cv_pipeline.resume_import import from_linkedin_pdf
    from src import cv_pipeline
    text = ("Coordonnées\nwww.linkedin.com/in/camille-\nmartin-exemple (LinkedIn)\nLanguages\n"
            "Anglais (Professional Working)\nCamille Martin\nÉtudiante ingénieure")

    def fake_from_text(text, reasoner, encoder=None):
        return {"header": {"full_name": "Camille Martin", "links": []},
                "extras": [{"label": "Langues", "text": "Anglais (Professional Working)"}]}, []
    import pytest as _pytest
    with _pytest.MonkeyPatch.context() as patch:
        patch.setattr(cv_pipeline.resume_import, "from_text", fake_from_text)
        cv, _ = from_linkedin_pdf(text, None)
    assert cv["header"]["links"] == [{"label": "LinkedIn", "url": "https://www.linkedin.com/in/camille-martin-exemple"}]
    assert cv["extras"][0]["text"] == "Anglais (professionnel)"


def test_the_linkedin_card_takes_the_profile_pdf(mongo, monkeypatch):
    from src.cv_pipeline.reasoner import Reasoner
    from tests.linkedin_like import linkedin_pdf
    monkeypatch.setattr(Reasoner, "available", lambda self: False)
    client = TestClient(main.app)
    client.post("/api/auth/register", json={"email": "ali@test.fr", "password": "un-mot-de-passe-long"})
    job = client.post("/api/resumes/import/mix", data={"github": "", "text": ""}, files=[
        ("linkedin", ("Profile.pdf", linkedin_pdf(), "application/pdf"))]).json()
    for _ in range(50):
        state = client.get(f"/api/jobs/{job['id']}").json()
        if state["status"] != "running":
            break
        time.sleep(0.1)
    # read as a PDF source (the model is off here, so it is reported, not lost)
    assert "LinkedIn (profil PDF)" in str(state)
    bad = client.post("/api/resumes/import/mix", data={"github": "", "text": ""},
                      files=[("linkedin", ("x.txt", b"bonjour", "text/plain"))])
    assert bad.status_code == 415 and "Enregistrer au format PDF" in bad.json()["detail"]
