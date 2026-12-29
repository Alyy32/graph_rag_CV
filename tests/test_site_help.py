"""The site assistant: answers about the platform, links only from the closed list."""
from __future__ import annotations

import json

import pytest

from src.cv_pipeline.site_help import CAREER, EXTERNAL, OFF_TOPIC, PAGES, answer, links


class FakeModel:
    def __init__(self, reply):
        self.reply, self._format, self.think, self.model, self.asked = reply, None, None, "fake", []

    def generate(self, system, user):
        self.asked.append(user)
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply, ensure_ascii=False)


def test_links_come_only_from_the_known_pages():
    out = links(["cv", "github", "https://phishing.example", "cv", "inconnu", "entreprises", "profil"])
    assert out == [{"label": PAGES["cv"][1], "path": "/cv"},
                   {"label": EXTERNAL["github"][1], "url": EXTERNAL["github"][0]},
                   {"label": PAGES["entreprises"][1], "path": "/entreprises"}]


def test_the_model_sees_the_site_and_the_students_state():
    model = FakeModel({"message": "Commence par Mon profil : dépose ton CV.", "links": ["profil"]})
    out = answer("Par où je commence ?", [], {"page": "/cv", "has_cv": False, "target_job": "", "resumes": 0}, model)
    assert out == {"message": "Commence par Mon profil : dépose ton CV.", "links": [{"label": PAGES["profil"][1], "path": "/profil"}],
                   "scope": "site"}
    asked = model.asked[0]
    assert all(key in asked for key in PAGES) and "CV dans Mon profil : non" in asked and PAGES["cv"][1] in asked


def test_an_unreadable_reply_is_an_error():
    with pytest.raises(ValueError):
        answer("?", [], {}, FakeModel("désolé"))


STATE = {"page": "/profil", "has_cv": True, "target_job": "Développeur web", "resumes": 1}


@pytest.mark.parametrize("written", ["Canberra.", "", "Voici un poème sur la mer…"])
def test_an_off_topic_question_gets_the_fixed_refusal_whatever_the_model_wrote(written):
    out = answer("Quelle est la capitale de l'Australie ?", [], STATE,
                 FakeModel({"scope": "hors_sujet", "message": written, "links": ["profil"]}))
    assert out == {"message": OFF_TOPIC, "links": [], "scope": "hors_sujet"}


def test_a_career_question_is_sent_to_the_advisor():
    out = answer("Data analyst ou développeur ?", [], STATE,
                 FakeModel({"scope": "carriere", "message": "Je te conseille data analyst.", "links": []}))
    assert out["message"] == CAREER and out["links"] == [{"label": PAGES["conseiller"][1], "path": "/conseiller"}]


def test_the_mailbox_is_a_page_the_copilot_knows():
    assert "messagerie" in PAGES and "Outlook" in PAGES["messagerie"][2]


def test_the_guide_names_buttons_that_exist():
    """The guide sent students to « Rédiger ma lettre » after the button had been renamed."""
    from pathlib import Path

    from src.cv_pipeline.site_help import PAGES
    page = (Path(__file__).parents[1] / "frontend/src/app/pages/companies/companies.html").read_text(encoding="utf-8")
    for button in ("Écrire mon e-mail", "E-mail standard", "J'ai postulé", "Trouver plus d'adresses", "Ajouter une entreprise"):
        assert button in PAGES["entreprises"][2] and button in page, button
