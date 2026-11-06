"""Tests for the CV parser rules.

These run without the models, so they are fast and can go in CI. Each case comes
from a real failure found while testing the parser on public CVs.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.cv_parser import (  # noqa: E402
    clean_title, detect_experiences, fold, is_body_text, role_hits, section_of,
    space_ratio, DATE_ANY_RE, DATE_RANGE_RE,
)


# ------------------------------------------------------------------ primitives
def test_fold_strips_accents_and_case():
    assert fold("Développeur") == "developpeur"
    assert fold("ÉLÈVE-INGÉNIEUR") == "eleve-ingenieur"


@pytest.mark.parametrize("line, expected", [
    ("Développeur Fullstack", 1),
    ("Software Engineer", 1),          # "engineer" only; "software" is not a role
    ("Coordinateur-Intégration", 1),
    ("Compétences techniques", 0),
    ("", 0),
])
def test_role_hits(line, expected):
    assert role_hits(line) == expected


def test_space_ratio_flags_glued_text():
    assert space_ratio("a normal line of text here") > 0.1
    assert space_ratio("AmazonWebServicesSolutionsArchitect") < 0.05


# ----------------------------------------------------------------------- dates
@pytest.mark.parametrize("text", [
    "juil. - août 2026",
    "August 20xx - Present",
    "2019 - 2021",
    "Sept. 2025 – Présent",
    "Avr. 2026 – Août 2026",
])
def test_date_range_recognised(text):
    assert DATE_RANGE_RE.search(text), text


def test_anonymised_year_is_a_date():
    """Sample CVs write 20xx; missing this cost the parser six CVs."""
    assert DATE_ANY_RE.search("April 20xx")
    assert DATE_ANY_RE.search("May 20XX")


def test_plain_words_are_not_dates():
    assert not DATE_RANGE_RE.search("Software Engineer")
    assert not DATE_ANY_RE.search("Software Engineer")


# -------------------------------------------------------------------- sections
@pytest.mark.parametrize("line, expected", [
    ("EXPÉRIENCE PROFESSIONNELLE", "experience"),
    ("Research Experience", "experience"),            # header not at line start
    ("ELEMENTARY TEACHING EXPERIENCE", "experience"),
    ("FORMATION", "education"),
    ("Education", "education"),
    ("COMPÉTENCES TECHNIQUES", "other"),
    ("CERTIFICATIONS", "other"),
    ("Développeur Fullstack Stagiaire", None),
])
def test_section_of(line, expected):
    assert section_of(line) == expected


def test_long_line_mentioning_experience_is_not_a_header():
    line = ("Élève-ingénieur en informatique avec une première expérience "
            "réussie en développement web et une appétence pour les SI")
    assert section_of(line) is None


# ------------------------------------------------------------------- body text
@pytest.mark.parametrize("line", [
    "• Jobdescription1",
    "Developed a dashboard for clients to track their orders",
    "Currently working as a substitute teacher throughout the district",
    "along with lead engineer who designed the bidding system",   # wrapped line
    "(cid:127) Conçu et déployé un assistant pédagogique",
])
def test_body_text_is_rejected(line):
    assert is_body_text(line)


@pytest.mark.parametrize("line", [
    "Software Engineer",
    "Développeur Backend Stagiaire",
    "Substitute Teacher August 20xx - Present",
])
def test_titles_are_not_body_text(line):
    assert not is_body_text(line)


# ----------------------------------------------------------------- clean_title
@pytest.mark.parametrize("raw, expected", [
    # the date is stripped and the project half dropped
    ("Développeur Fullstack Stagiaire | Portail Client ERP juil. - août 2026",
     "Développeur Fullstack Stagiaire"),
    ("Substitute Teacher August 20xx – Present", "Substitute Teacher"),
    # US "Title, Employer, City" collapses to the role
    ("Researcher, Undergraduate Biotechnology Lab, Cal Poly, San Luis Obispo, CA April 20xx",
     "Researcher"),
])
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected


def test_short_dashed_title_is_kept_whole():
    """'Stagiaire Cybersécurité - Audit Conformité ICT' is one title, not two.

    Splitting it dropped 'Audit Conformité' and the match fell from IT auditor to
    cyber incident responder.
    """
    out = clean_title("Stagiaire Cybersécurité – Audit Conformité ICT")
    assert "Audit" in out and "Cybersécurité" in out


def test_leading_name_is_stripped_in_the_banner():
    out = clean_title("Najjar Élève-ingénieur Data & IA", strip_leading_name=True)
    assert out.startswith("Élève-ingénieur")


# ----------------------------------------------------------- end-to-end on text
FRENCH_CV = """ALI BEN NAJJAR
Élève-ingénieur Informatique | Développeur Fullstack
Stage PFE de 6 mois dès janvier 2027 | Mobilité France entière
COMPÉTENCES TECHNIQUES
Backend & APIs : Java 21, Spring Boot, Flask
EXPÉRIENCE PROFESSIONNELLE
Développeur Fullstack Stagiaire | Portail Client ERP juil. - août 2026
ETC TN, Tunisie | À distance
Création from scratch d'un tableau de bord Angular
Développeur Backend Stagiaire | Plateforme E-learning juin - août 2025
FORMATION
Cycle ingénieur en informatique, spécialité Génie Logiciel
"""


def test_detect_experiences_on_a_french_cv():
    titles = detect_experiences(FRENCH_CV)
    assert "Développeur Fullstack Stagiaire" in titles
    assert "Développeur Backend Stagiaire" in titles


def test_seeking_banner_is_not_a_job():
    titles = detect_experiences(FRENCH_CV)
    assert not any("Stage PFE" in t for t in titles)


def test_degree_is_not_a_job():
    titles = detect_experiences(FRENCH_CV)
    assert not any("Cycle ingénieur" in t for t in titles)


def test_section_header_is_not_a_job():
    titles = detect_experiences(FRENCH_CV)
    assert "COMPÉTENCES TECHNIQUES" not in titles
    assert "EXPÉRIENCE PROFESSIONNELLE" not in titles


def test_duties_are_not_jobs():
    titles = detect_experiences(FRENCH_CV)
    assert not any(t.startswith("Création") for t in titles)


def test_titles_keep_cv_order():
    titles = detect_experiences(FRENCH_CV)
    fullstack = titles.index("Développeur Fullstack Stagiaire")
    backend = titles.index("Développeur Backend Stagiaire")
    assert fullstack < backend


def test_empty_input_is_safe():
    assert detect_experiences("") == []
    assert detect_experiences("\n\n   \n") == []


def test_no_duplicate_titles():
    titles = detect_experiences(FRENCH_CV + FRENCH_CV)
    assert len(titles) == len(set(titles))
