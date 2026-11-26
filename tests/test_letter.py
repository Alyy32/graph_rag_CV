"""The per-company letter: sources read cleanly, the model held to them."""
from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.letter import (  # noqa: E402
    cv_lines, mailto_with, schema, site_facts, unsupported_terms, write_letter,
)

HOME = """<html><head><meta name="description" content="Cadoles accompagne les
collectivités dans leurs projets open source depuis 2011."></head><body>
<nav>Accueil Services Contact</nav>
<script>var x = "Nous utilisons des cookies pour tout";</script>
<h1>Cadoles</h1><p>Nous concevons des logiciels libres pour les collectivités locales et les écoles.</p>
<p>Ce site utilise des cookies pour mesurer l'audience de nos pages.</p>
<footer>© 2026 Cadoles, tous droits réservés</footer></body></html>"""

CV = """MARIE DUBOIS
marie.dubois@example.com - 06 12 34 56 78
COMPÉTENCES
Python, SQL, pandas, scikit-learn
Stage développeuse data - Groupe Seb, Dijon, juin 2025 - août 2025
J'ai construit un pipeline de nettoyage de données pour les ventes de 12 pays
J'ai entraîné un modèle de prévision de la demande"""

COMPANY = {"name": "CADOLES", "city": "DIJON", "website": "https://cadoles.com",
           "email": "contact@cadoles.com"}
PATH = {"sector": "K62.2", "sector_label": "Activités de conseil en informatique"}


class FakeReasoner:
    def __init__(self, reply):
        self.reply, self._format, self.think, self.prompts = reply, None, None, []

    def generate(self, system, user):
        self.prompts.append((self._format, user))
        if isinstance(self.reply, Exception):
            raise self.reply
        return json.dumps(self.reply, ensure_ascii=False)


GOOD = ("Madame, Monsieur, Cadoles conçoit des logiciels libres pour les collectivités "
        "locales, un domaine où je souhaite mettre mes compétences en données au service "
        "de projets utiles. Lors de mon stage chez Groupe Seb, j'ai construit un pipeline "
        "de nettoyage de données pour les ventes de 12 pays, et j'ai entraîné un modèle de "
        "prévision de la demande. Je travaille avec Python, SQL et pandas. Je souhaiterais "
        "effectuer mon stage de data scientist au sein de votre équipe à Dijon et "
        "contribuer à vos projets. Je reste à votre disposition pour un entretien. "
        "Je vous prie d'agréer, Madame, Monsieur, mes salutations distinguées.")


def test_site_facts_keep_what_the_company_says_and_drop_the_noise():
    facts = site_facts([HOME])
    assert facts[0].startswith("Cadoles accompagne les collectivités")      # meta first
    assert any("logiciels libres" in f for f in facts)
    assert not any("cookie" in f.lower() or "©" in f or "Accueil" in f for f in facts)


def test_cv_lines_never_carry_contact_details():
    lines = cv_lines(CV)
    assert not any("@" in line or "06 12" in line for line in lines)
    assert "J'ai entraîné un modèle de prévision de la demande" in lines


def test_a_letter_drawn_from_the_sources_has_nothing_unsupported():
    reasoner = FakeReasoner({"faits_entreprise": [2], "lignes_cv": [2, 3, 4], "lettre": GOOD})
    letter = write_letter(reasoner, COMPANY, PATH, "data scientist", CV, pages=[HOME],
                          skills=["statistics"])
    assert not letter.generic and letter.unsupported == []
    assert any("logiciels libres" in f for f in letter.site_facts_used)
    assert len(letter.cv_lines_used) == 3
    assert reasoner._format is None and reasoner.think is None            # restored


def test_invented_names_and_numbers_are_flagged():
    invented = GOOD.replace("Groupe Seb", "Airbus").replace("12 pays", "40 pays") + \
        " J'ai aussi utilisé TensorFlow et Kubernetes en 2023."
    flagged = unsupported_terms(invented, site_facts([HOME]) + cv_lines(CV))
    for term in ("Airbus", "40", "TensorFlow", "Kubernetes", "2023"):
        assert term in flagged, term
    assert "Python" not in flagged and "Dijon" not in flagged and "Madame" not in flagged


def test_spacing_differences_are_not_inventions():
    assert unsupported_terms("Je maîtrise PowerBI.", ["Tableaux de bord Power BI"]) == []


def test_an_email_or_link_in_the_letter_is_flagged():
    flagged = unsupported_terms("Écrivez-moi à moi@exemple.fr ou https://x.io",
                                ["rien de tout cela"])
    assert "moi@exemple.fr" in flagged and any("x.io" in t for t in flagged)


def test_the_schema_admits_only_sources_that_exist():
    s = schema(3, 5)
    assert s["properties"]["faits_entreprise"]["items"]["enum"] == [1, 2, 3]
    assert s["properties"]["lignes_cv"]["items"]["enum"] == [1, 2, 3, 4, 5]
    assert schema(0, 5)["properties"]["faits_entreprise"]["maxItems"] == 0


def test_a_model_failure_falls_back_to_the_generic_letter():
    letter = write_letter(FakeReasoner(ConnectionError("ollama down")), COMPANY, PATH,
                          "data scientist", CV, pages=[HOME])
    assert letter.generic and "CADOLES" in letter.text and "ConnectionError" in letter.error


def test_an_empty_cv_gives_the_generic_letter_without_calling_the_model():
    reasoner = FakeReasoner({"lettre": GOOD})
    letter = write_letter(reasoner, COMPANY, PATH, "data scientist", "", pages=[HOME])
    assert letter.generic and reasoner.prompts == []


def test_the_mailto_carries_the_letter():
    link = mailto_with("contact@cadoles.com", "data scientist", GOOD)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
    assert link.startswith("mailto:contact@cadoles.com?")
    assert query["body"][0] == GOOD


def test_feminine_wording_comes_from_the_cv_not_the_name():
    from src.cv_pipeline.letter import writes_in_feminine
    assert writes_in_feminine("Élève-ingénieure 5e année") is True
    assert writes_in_feminine("Développeur Fullstack\nMARIE DUBOIS") is False


def test_the_prompt_asks_for_feminine_agreement_when_the_cv_uses_it():
    reasoner = FakeReasoner({"faits_entreprise": [1], "lignes_cv": [1], "lettre": GOOD})
    write_letter(reasoner, COMPANY, PATH, "data scientist", CV.replace(
        "COMPÉTENCES", "Élève-ingénieure\nCOMPÉTENCES"), pages=[HOME])
    assert "féminin" in reasoner.prompts[0][1]


def test_only_sentences_about_the_student_are_put_to_the_judge():
    from src.cv_pipeline.letter import student_sentences
    letter = ("Madame, Monsieur,\n\nCadoles conçoit des logiciels libres depuis 2011. "
              "J'ai construit un pipeline de nettoyage de données. "
              "Je reste à votre disposition pour un entretien.\n"
              "Je vous prie d'agréer, Madame, Monsieur, mes salutations distinguées.")
    assert student_sentences(letter) == ["J'ai construit un pipeline de nettoyage de données."]


def test_the_judge_flags_an_unsupported_fact_but_not_motivation():
    from src.cv_pipeline.letter import JUDGE_SCHEMA, judge_claims

    class Judge:
        _format, think = None, None

        def generate(self, system, user):
            assert self._format is JUDGE_SCHEMA and self.think is False
            if "Kubernetes" in user:
                return '{"nature": "fait", "justifiee": false}'
            if "ravie" in user:
                return '{"nature": "motivation", "justifiee": false}'
            return '{"nature": "fait", "justifiee": true}'

    judge = Judge()
    flagged = judge_claims(judge, ["J'ai déployé Kubernetes en production.",
                                   "Je serais ravie de vous rejoindre.",
                                   "J'ai entraîné un modèle de prévision."], cv_lines(CV), [])
    assert flagged == ["J'ai déployé Kubernetes en production."]
    assert judge._format is None


def test_headings_and_the_name_line_are_not_cv_content():
    lines = cv_lines(CV)
    assert "COMPÉTENCES" not in lines and "MARIE DUBOIS" not in lines
    assert "Python, SQL, pandas, scikit-learn" in lines
