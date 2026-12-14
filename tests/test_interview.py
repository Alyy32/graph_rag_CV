"""Interview preparation: company facts from its site, answer ideas from the CV, nothing invented."""
from __future__ import annotations

import json

import pytest

from src.cv_pipeline import interview

CV = """Camille Exemple
Assistante comptable (alternance) — Cabinet Exemple, Lyon — 2024-2026
Saisie des pièces comptables et rapprochements bancaires.
Préparation des déclarations de TVA pour les petites entreprises.
BTS Comptabilité et gestion — 2026"""


class Model:
    def __init__(self, reply):
        self.reply, self._format, self.think, self.model, self.asked = reply, None, None, "fake", []

    def generate(self, system, user):
        self.asked.append(user)
        return json.dumps(self.reply, ensure_ascii=False)


def run(reply, monkeypatch, facts=("Le cabinet accompagne 300 TPE de la région lyonnaise.", "Il recrute des alternants chaque année.")):
    monkeypatch.setattr(interview, "read_company_site", lambda website, fetcher: ["<html></html>"])
    monkeypatch.setattr(interview, "site_facts", lambda pages: list(facts))
    model = Model(reply)
    out = interview.prepare(model, {"name": "Cabinet Exemple", "city": "Lyon", "website": "https://exemple.fr"},
                            "comptable", CV, fetcher=object())
    return out, model


def test_answers_rest_on_a_cv_line_and_company_facts_on_its_site(monkeypatch):
    out, model = run({"company": [1, 9], "questions": [
        {"question": "Parlez-moi de votre alternance.", "why": "Voir ton autonomie.", "cv_line": 3,
         "hint": "Raconte la saisie des pièces et les rapprochements bancaires."},
        {"question": "Que savez-vous de nous ?", "why": "Ta motivation."}],
        "ask_them": ["Comment se passe l'intégration des alternants ?"], "tips": ["Arrive 10 minutes en avance."]},
        monkeypatch)
    assert "S1. Le cabinet accompagne" in model.asked[0] and "C3. Saisie des pièces" in model.asked[0]
    assert out.company == ["Le cabinet accompagne 300 TPE de la région lyonnaise."]        # S9 does not exist
    assert out.questions[0]["from_cv"] == "Saisie des pièces comptables et rapprochements bancaires."
    assert "hint" not in out.questions[1] and out.ask_them and out.site_read


def test_an_answer_idea_citing_a_tool_the_cv_does_not_have_is_dropped(monkeypatch):
    out, _ = run({"company": [], "questions": [
        {"question": "Quels logiciels maîtrisez-vous ?", "why": "Outils.", "cv_line": 3,
         "hint": "Dis que tu as fait la saisie sous Cegid et SAP."}], "ask_them": []}, monkeypatch)
    assert "hint" not in out.questions[0]
    assert out.dropped and "Cegid" in out.dropped[0]["why"]


def test_an_empty_cv_is_an_error(monkeypatch):
    monkeypatch.setattr(interview, "read_company_site", lambda website, fetcher: [])
    with pytest.raises(ValueError):
        interview.prepare(Model({}), {"name": "X"}, "comptable", "", fetcher=object())


def test_source_numbers_are_removed_and_advice_naming_unknown_products_is_dropped(monkeypatch):
    out, _ = run({"company": [1], "questions": [
        {"question": "Pourquoi nous (S2) ?", "why": "Le cabinet recrute des alternants (S2, S1)."}],
        "ask_them": ["Comment intégrez-vous les alternants ?", "Utilisez-vous Pennylane au quotidien ?"],
        "tips": ["Relis la page sur les TPE (S1)."]}, monkeypatch)
    assert out.questions[0] == {"question": "Pourquoi nous ?", "why": "Le cabinet recrute des alternants."}
    assert out.ask_them == ["Comment intégrez-vous les alternants ?"]
    assert any("Pennylane" in d["why"] for d in out.dropped)
    assert out.tips == ["Relis la page sur les TPE."]


def test_a_language_level_is_not_mistaken_for_a_source_number():
    assert interview._clean("Mets en avant ton anglais C1 (S2).") == "Mets en avant ton anglais C1."
