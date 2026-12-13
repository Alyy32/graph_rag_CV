"""The site assistant: answers about the platform, links only from the closed list."""
from __future__ import annotations

import json

import pytest

from src.cv_pipeline.site_help import EXTERNAL, PAGES, answer, links


class FakeModel:
    def __init__(self, reply):
        self.reply, self._format, self.think, self.model, self.asked = reply, None, None, "fake", []

    def generate(self, system, user):
        self.asked.append(user)
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply, ensure_ascii=False)


def test_links_come_only_from_the_known_pages():
    out = links(["cv", "linkedin_export", "https://phishing.example", "cv", "inconnu", "entreprises", "profil"])
    assert out == [{"label": PAGES["cv"][1], "path": "/cv"},
                   {"label": EXTERNAL["linkedin_export"][1], "url": EXTERNAL["linkedin_export"][0]},
                   {"label": PAGES["entreprises"][1], "path": "/entreprises"}]


def test_the_model_sees_the_site_and_the_students_state():
    model = FakeModel({"message": "Commence par Mon profil : dépose ton CV.", "links": ["profil"]})
    out = answer("Par où je commence ?", [], {"page": "/cv", "has_cv": False, "target_job": "", "resumes": 0}, model)
    assert out == {"message": "Commence par Mon profil : dépose ton CV.", "links": [{"label": PAGES["profil"][1], "path": "/profil"}]}
    asked = model.asked[0]
    assert all(key in asked for key in PAGES) and "CV dans Mon profil : non" in asked and PAGES["cv"][1] in asked


def test_an_unreadable_reply_is_an_error():
    with pytest.raises(ValueError):
        answer("?", [], {}, FakeModel("désolé"))
