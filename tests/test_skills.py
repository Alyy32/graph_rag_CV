"""Tests for CV skill extraction and the gap against a target occupation.

The lexicon tier needs no model and is always exercised. The semantic tier and
the graph expansion skip themselves when the models or Neo4j are absent.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.graph import EscoGraph  # noqa: E402
from src.cv_pipeline.skills import (  # noqa: E402
    SKILLS_CSV, SkillExtractor, build_lexicon, fold, load_skill_rows,
)

needs_data = pytest.mark.skipif(not SKILLS_CSV.exists(),
                                reason="ESCO skills export not present")

CV = """ALI BEN NAJJAR
Élève-ingénieur Informatique | Développeur Fullstack
COMPÉTENCES TECHNIQUES
Frontend & Web : Angular, TypeScript, HTML5, CSS3, RxJS
Backend & APIs : Java, Python, Spring Boot, Flask, API RESTful
Bases de données : MySQL, PostgreSQL, Neo4j
DevOps & Outils : Git, Docker, Jenkins, Linux
LANGUES
Anglais, Français
EXPÉRIENCE PROFESSIONNELLE
Développeur Fullstack Stagiaire | Portail Client ERP juil. - août 2026
Création from scratch d'un tableau de bord Angular avec Flask
"""


@pytest.fixture(scope="module")
def extractor():
    if not SKILLS_CSV.exists():
        pytest.skip("ESCO skills export not present")
    return SkillExtractor()


# ------------------------------------------------------------------- lexicon
@needs_data
def test_lexicon_covers_labels_and_synonyms():
    lexicon = build_lexicon(load_skill_rows())
    assert len(lexicon) > 100_000
    assert "python" in lexicon
    assert "cybersecurite" in lexicon       # French, accents folded


@needs_data
def test_known_technologies_resolve(extractor):
    found = {s.evidence.lower(): s.label for s in extractor.extract(CV, False).skills}
    assert found.get("java") == "Java (computer programming)"
    assert found.get("python") == "Python (computer programming)"
    assert found.get("angular") == "Angular"
    assert found.get("mysql") == "MySQL"


@needs_data
def test_french_and_english_both_link(extractor):
    labels = {s.label for s in extractor.extract(CV, False).skills}
    assert "English" in labels and "French" in labels


# -------------------------------------------------------------- false positives
@needs_data
def test_function_word_is_not_a_skill(extractor):
    """'avec' is an ESCO alternative label and was matching mobile device management."""
    result = extractor.extract("Conception du backend avec Flask", False)
    assert all(s.evidence.lower() != "avec" for s in result.skills)


@needs_data
def test_common_word_in_prose_is_not_a_skill(extractor):
    """'Création from scratch' must not match Scratch (computer programming)."""
    labels = {s.label for s in extractor.extract(CV, False).skills}
    assert "Scratch (computer programming)" not in labels


@needs_data
def test_sentences_are_not_treated_as_skill_items(extractor):
    text = ("COMPÉTENCES\nOutil interactif d'audit de conformité NIS2 pour PME, "
            "déjà utilisé pour auditer un client réel\n")
    assert all(len(item.split()) <= 5 for item in extractor.extract(text, False).unmatched)


# ------------------------------------------------------------------ unmatched
@needs_data
def test_technologies_absent_from_esco_are_recognised_by_onet(extractor):
    """ESCO classifies competences, not software products, so it has no Docker,
    Spring Boot or Neo4j. O*NET does. They must be recognised as technologies
    rather than dropped into the unknown bucket."""
    if not extractor.onet:
        pytest.skip("O*NET technology catalogue not downloaded")
    result = extractor.extract(CV, False)
    names = {t.name.lower() for t in result.technologies}
    assert {"docker", "spring boot", "neo4j"} <= names
    unmatched = {item.lower() for item in result.unmatched}
    assert not ({"docker", "spring boot", "neo4j"} & unmatched)


@needs_data
def test_technologies_carry_their_category_and_demand(extractor):
    if not extractor.onet:
        pytest.skip("O*NET technology catalogue not downloaded")
    by_name = {t.name: t for t in extractor.extract(CV, False).technologies}
    docker = by_name.get("Docker")
    assert docker is not None
    assert docker.category == "Application server software"
    assert docker.hot is True
    assert docker.onet_occupations > 0


@needs_data
def test_truly_unknown_terms_still_surface(extractor):
    """Neither ESCO nor O*NET has RxJS. It must not be silently dropped."""
    unmatched = {item.lower() for item in extractor.extract(CV, False).unmatched}
    assert "rxjs" in unmatched


@needs_data
def test_contact_line_links_are_not_skills(extractor):
    """A contact line naming LinkedIn and GitHub lists links, not technologies."""
    text = "Ali Ben Najjar\nali@example.com | LinkedIn | GitHub: Alyy32\n"
    result = extractor.extract(text, False)
    assert not result.technologies


@needs_data
def test_empty_input(extractor):
    result = extractor.extract("")
    assert result.skills == [] and result.unmatched == []


@needs_data
def test_no_duplicate_skills(extractor):
    uris = extractor.extract(CV + CV, False).uris
    assert len(uris) == len(set(uris))


@needs_data
def test_exact_matches_score_one_and_carry_evidence(extractor):
    for skill in extractor.extract(CV, False).skills:
        assert skill.method == "exact"
        assert skill.score == 1.0
        assert skill.evidence
        assert fold(skill.evidence)


# --------------------------------------------------------------- gap analysis
@pytest.fixture(scope="module")
def neo_graph():
    graph = EscoGraph(prefer_neo4j=True)
    if graph.backend != "neo4j":
        graph.close()
        pytest.skip(f"Neo4j unreachable ({graph.neo4j_error})")
    yield graph
    graph.close()


SOFTWARE_DEVELOPER = "http://data.europa.eu/esco/occupation/f2b15a0e-e65a-438a-affb-29b9d50b77d1"


def test_hierarchy_expansion_is_neo4j_only(neo_graph):
    java = "http://data.europa.eu/esco/skill/19a8293b-8e95-4de3-983f-77484079c389"
    broader = neo_graph.expand_skills([java], hops=1)
    assert broader, "Java should roll up to computer programming"
    with EscoGraph(prefer_neo4j=False) as csv_graph:
        assert csv_graph.expand_skills([java], hops=1) == {}


@needs_data
def test_expansion_lifts_coverage_and_explains_it(extractor, neo_graph):
    """A CV lists technologies, an occupation requires competences. Without the
    hierarchy the two never meet and coverage reads 0%."""
    result = extractor.extract(CV, False)
    occupation = neo_graph.skills(SOFTWARE_DEVELOPER)
    if not occupation:
        pytest.skip("software developer URI not in this ESCO build")

    flat = extractor.gap_against(neo_graph, SOFTWARE_DEVELOPER, result, hops=0)
    walked = extractor.gap_against(neo_graph, SOFTWARE_DEVELOPER, result, hops=1)
    assert walked["coverage"] > flat["coverage"]

    through_graph = [c for c in walked["covered"] if c["via"] == "broader"]
    assert through_graph, "expansion should cover something"
    for covered in through_graph:
        assert covered["because"], "a covered requirement must say why"


@needs_data
def test_gap_arithmetic_holds(extractor, neo_graph):
    result = extractor.extract(CV, False)
    gap = extractor.gap_against(neo_graph, SOFTWARE_DEVELOPER, result, hops=1)
    if not gap["required"]:
        pytest.skip("software developer URI not in this ESCO build")
    assert len(gap["covered"]) + len(gap["missing"]) == gap["required"]
    assert gap["coverage"] == pytest.approx(len(gap["covered"]) / gap["required"], abs=1e-3)
