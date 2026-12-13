"""Filling a CV from an existing CV or GitHub -- without adding anything."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main
from src.cv_pipeline.resume_import import Source, from_github, from_text, merge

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


# ------------------------------------------------------------ mixed sources
def test_the_same_internship_from_two_sources_is_kept_once_and_completed():
    from_pdf = {"experience": [{"role": "Stagiaire data", "organization": "Entreprise Exemple",
                                "dates": "juin – août 2026", "bullets": ["Ma ligne, écrite par moi."]}],
                "skills": [{"category": "Données", "items": "Python, SQL"}]}
    from_text_cv = {"header": {"email": "camille.martin@exemple.fr"},
               "experience": [{"role": "Data intern", "organization": "ENTREPRISE EXEMPLE SAS", "place": "Lyon",
                               "dates": "juin – août 2026", "bullets": ["Une autre version."]},
                              {"role": "Développeuse bénévole", "organization": "Association Exemple",
                               "dates": "2025 – présent"}],
               "skills": [{"category": "Autres compétences", "items": "python, Docker"}]}
    out = merge(from_pdf, from_text_cv)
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
        ("pdfs", ("scanne.pdf", b"%PDF-1.7 rien de lisible", "application/pdf"))]).json()
    for _ in range(50):
        state = client.get(f"/api/jobs/{job['id']}").json()
        if state["status"] != "running":
            break
        time.sleep(0.1)
    assert state["status"] == "done", state
    result = state["result"]
    assert result["sources"] == ["GitHub camille-dev"]
    assert [p["source"] for p in result["problems"]] == ["scanne"]          # unreadable PDF, reported
    cv = result["data"]
    assert {p["title"] for p in cv["projects"]} >= {"Mri classifier"}        # from GitHub
    assert {link["label"] for link in cv["header"]["links"]} == {"GitHub : camille-dev"}
    assert client.post("/api/resumes/import/mix", data={"github": "", "text": ""}).status_code == 422
    assert client.post("/api/resumes/import/linkedin").status_code in (404, 405)     # LinkedIn is gone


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


def test_a_new_business_term_is_refused_but_a_rewording_passes():
    source = Source("Saisie des pièces comptables, rapprochements bancaires. Stage : suivi des factures fournisseurs.\n"
                    "Accueil et conseil des clientes, encaissement. Préparation des véhicules avant livraison.")
    assert not source.supported("Suivi des factures fournisseurs et lettrage des comptes.")   # "lettrage": never said
    assert not source.supported("Rapprochements bancaires mensuels.")                          # "mensuels": never said
    assert source.supported("Saisie des pièces comptables pour les dossiers clients.")          # rewording words only
    assert source.says("Accueil client") and source.says("Préparation véhicules avant livraison")
    assert not source.says("Gestion de la paie") and not source.says("Accueil client sous Salesforce")
