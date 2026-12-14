"""The line-by-line review, with a scripted model: what reaches the student is checked by code."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.resume_review import accept, review  # noqa: E402

CV = {
    "header": {"full_name": "Sam Exemple", "title": "Étudiant", "email": "sam@exemple.fr"},
    "profile": "Étudiant en informatique.",
    "skills": [{"category": "Langages", "items": "Python, SQL"}],
    "experience": [{"role": "Stagiaire développeur", "organization": "Entreprise Exemple", "dates": "2026",
                    "bullets": ["Participation au développement d'une API en Python pour la gestion des stocks.",
                                "Tests divers."]}],
    "projects": [],
}


class FakeModel:
    def __init__(self, reply):
        self.reply, self._format, self.think, self.model = reply, None, None, "fake"

    def generate(self, system, user):
        return json.dumps(self.reply, ensure_ascii=False)


def run(suggestions, questions=None):
    model = FakeModel({"summary": "Bon début.", "scores": [{"section": "experience", "score": 6, "note": "Pas de résultat."},
                                                           {"section": "nope", "score": 3}],
                       "suggestions": suggestions, "questions": questions or []})
    return review(CV, model, "développeur de logiciels")


def test_a_rewording_of_the_cv_is_shown_with_before_and_after():
    out = run([{"op": "set_line", "section": "experience", "index": 0, "line": 0,
                "value": "Développement d'une **API** en **Python** pour la gestion des stocks.",
                "why": "commence par l'action"}])
    [s] = out["suggestions"]
    assert s["before"].startswith("Participation") and s["after"].startswith("Développement")
    assert s["where"] == "Expérience · Stagiaire développeur · ligne 1"
    assert [x["section"] for x in out["scores"]] == ["experience"]          # an unknown section is left out


def test_an_invented_figure_never_reaches_the_student():
    out = run([{"op": "set_line", "section": "experience", "index": 0, "line": 0,
                "value": "Développement d'une API Python utilisée par 300 magasins.", "why": "résultat"}],
              [{"about": "API", "question": "Combien de magasins l'utilisaient ?"}])
    assert out["suggestions"] == [] and out["dropped"] == 1
    assert out["questions"][0]["question"].startswith("Combien")


def test_no_change_and_unknown_lines_are_dropped():
    out = run([{"op": "set_line", "section": "experience", "index": 0, "line": 1, "value": "Tests divers.", "why": "x"},
               {"op": "set_line", "section": "experience", "index": 5, "line": 0, "value": "Tests.", "why": "x"},
               {"op": "rewrite_everything", "why": "x"}])
    assert out["suggestions"] == []


def test_accepted_suggestions_are_applied_together_on_the_reviewed_cv():
    data = accept(CV, [
        {"op": "set_line", "section": "experience", "index": 0, "line": 0,
         "value": "Développement d'une **API** en **Python** pour la gestion des stocks."},
        {"op": "remove_line", "section": "experience", "index": 0, "line": 1},
        {"op": "set_profile", "value": "Étudiant en informatique, je cherche un stage de développement."}])
    assert data["experience"][0]["bullets"] == ["Développement d'une **API** en **Python** pour la gestion des stocks."]
    assert data["profile"].endswith("développement.")


def test_an_empty_cv_is_not_reviewed():
    with pytest.raises(ValueError):
        review({"header": {"full_name": "X"}}, FakeModel({}), "")


def test_a_reworded_line_that_slips_in_new_facts_is_refused():
    out = run([{"op": "set_line", "section": "experience", "index": 0, "line": 0,
                "value": "Développement d'une API en Python pour la gestion des stocks (feature engineering, outliers).",
                "why": "précise la méthode"}])
    assert out["suggestions"] == [] and out["dropped"] == 1


def test_a_question_says_which_line_in_words():
    out = run([], [{"about": "experience[0].line 1", "question": "Combien de **tests** ?"}])
    assert out["questions"][0] == {"id": "q1", "about": "Stagiaire développeur · ligne 2", "line": "Tests divers.",
                                   "question": "Combien de tests ?"}


class Scripted(FakeModel):
    """Replies in turn: the review, then the correction round."""
    def __init__(self, *replies):
        super().__init__(None)
        self.replies, self.asked = list(replies), []

    def generate(self, system, user):
        self.asked.append(user)
        return json.dumps(self.replies.pop(0), ensure_ascii=False)


def test_a_refused_suggestion_is_sent_back_once_with_its_new_words_and_comes_back_clean():
    model = Scripted(
        {"summary": "ok", "scores": [], "suggestions": [
            {"op": "set_line", "section": "experience", "index": 0, "line": 0,
             "value": "Développement d'une API en Python et TypeScript pour la gestion des stocks.", "why": "action"}]},
        {"suggestions": [{"op": "set_line", "section": "experience", "index": 0, "line": 0,
                          "value": "Développement d'une **API** en **Python** pour la gestion des stocks.", "why": "action"}],
         "questions": [{"about": "experience[0].line 0", "question": "As-tu utilisé TypeScript ?"}]})
    out = review(CV, model, "développeur de logiciels")
    assert "TypeScript" in model.asked[1] and "MOTS ABSENTS DU CV" in model.asked[1]
    assert [s["after"] for s in out["suggestions"]] == ["Développement d'une **API** en **Python** pour la gestion des stocks."]
    assert out["questions"][0]["question"] == "As-tu utilisé TypeScript ?" and out["dropped"] == 0


def test_a_short_claim_the_cv_does_not_make_is_refused():
    out = run([{"op": "set_header", "field": "objective", "value": "Stage de fin d'études en développement Python.", "why": "x"}])
    assert out["suggestions"] == [] and "fin d'etudes" in out["refused"][0]["new"]
