"""Tests for the matching engine.

The tests that need the trained models are skipped automatically when the models
are absent, so the suite still runs on a fresh clone or in CI.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.match import (  # noqa: E402
    BLEND_WEIGHT, DEFAULT_RERANKER, DEFAULT_RETRIEVER, Experience, RETRIEVER_SCALE,
    TEMPERATURE, load_occupations, passage_text, query_body, softmax,
    DEFAULT_OCCUPATIONS, FALLBACK_OCCUPATIONS,
)

MODELS_PRESENT = (DEFAULT_RETRIEVER / "model.safetensors").exists()
needs_models = pytest.mark.skipif(not MODELS_PRESENT, reason="trained models not present")


# ------------------------------------------------- input formats (the contract)
def test_query_body_matches_training_format():
    """These strings are part of the trained model. Changing them silently
    degrades every prediction, so the format is pinned here."""
    exps = [Experience("data scientist"), Experience("ML engineer"), Experience("cashier")]
    assert query_body(exps, 0) == "data scientist (next: ML engineer). "
    assert query_body(exps, 1) == "ML engineer (previous: data scientist; next: cashier). "
    assert query_body(exps, 2) == "cashier (previous: ML engineer). "


def test_query_body_includes_the_description():
    exps = [Experience("cook", "Prepped food in a busy kitchen.")]
    assert query_body(exps, 0) == "cook. Prepped food in a busy kitchen."


def test_query_body_without_context():
    exps = [Experience("data scientist"), Experience("ML engineer")]
    assert query_body(exps, 0, context="none") == "data scientist. "


def test_passage_text_format():
    assert passage_text({"title": "cook", "desc": "Cooks prepare food"}) == \
        "passage: cook: Cooks prepare food"
    assert passage_text({"title": "cook", "desc": ""}) == "passage: cook"


def test_blend_constants_are_the_tuned_ones():
    assert (BLEND_WEIGHT, RETRIEVER_SCALE) == (2.0, 20.0)
    assert TEMPERATURE == 4.0


# -------------------------------------------------------------------- coercion
@pytest.mark.parametrize("value, title, text", [
    ("data scientist", "data scientist", ""),
    ({"title": "cook", "text": "kitchen"}, "cook", "kitchen"),
    ({"experience_title": "cook", "description": "kitchen"}, "cook", "kitchen"),
    (Experience("cook", "kitchen"), "cook", "kitchen"),
])
def test_experience_coerce(value, title, text):
    experience = Experience.coerce(value)
    assert (experience.title, experience.text) == (title, text)


def test_experience_coerce_rejects_nonsense():
    with pytest.raises(TypeError):
        Experience.coerce(42)


# --------------------------------------------------------------------- softmax
def test_softmax_sums_to_one():
    assert softmax(np.array([3.0, 1.0, 0.2])).sum() == pytest.approx(1.0)


def test_temperature_flattens_without_reordering():
    scores = np.array([10.0, 8.0, 2.0])
    sharp, smooth = softmax(scores), softmax(scores, 4.0)
    assert sharp[0] > smooth[0]                       # less overconfident
    assert list(np.argsort(-sharp)) == list(np.argsort(-smooth))   # same ranking


# -------------------------------------------------------------------- the ESCO
def test_esco_catalogue_loads_and_is_complete():
    path = DEFAULT_OCCUPATIONS if DEFAULT_OCCUPATIONS.exists() else FALLBACK_OCCUPATIONS
    if not path.exists():
        pytest.skip("ESCO catalogue not present")
    occupations = load_occupations(path)
    assert len(occupations) == 3039
    sample = next(iter(occupations.values()))
    assert set(sample) == {"title", "alts", "desc", "isco", "title_fr", "desc_fr"}
    # every occupation has ESCO's French label for the French interface
    assert sum(1 for o in occupations.values() if o["title_fr"]) == 3039


def test_the_models_still_read_english_only():
    """The French labels are for display. The retriever and re-ranker were
    trained and measured on the English title and description; feeding them
    anything else would silently void the measured accuracy."""
    from src.cv_pipeline.match import passage_text
    path = DEFAULT_OCCUPATIONS if DEFAULT_OCCUPATIONS.exists() else FALLBACK_OCCUPATIONS
    if not path.exists():
        pytest.skip("ESCO catalogue not present")
    info = next(o for o in load_occupations(path).values() if o["title_fr"] and o["desc"])
    text = passage_text(info)
    assert info["title"] in text and info["desc"] in text
    assert info["title_fr"] not in text


def test_description_is_cut_to_its_first_sentence():
    path = DEFAULT_OCCUPATIONS if DEFAULT_OCCUPATIONS.exists() else FALLBACK_OCCUPATIONS
    if not path.exists():
        pytest.skip("ESCO catalogue not present")
    for info in load_occupations(path).values():
        assert ". " not in info["desc"]


# ------------------------------------------------------- end to end, needs GPU/CPU models
@pytest.fixture(scope="module")
def matcher():
    from src.cv_pipeline.match import OccupationMatcher
    return OccupationMatcher()


@needs_models
def test_obvious_titles_land_on_the_right_occupation(matcher):
    for title, expected in [("data scientist", "data scientist"),
                            ("cashier", "cashier"),
                            ("software developer", "software developer")]:
        top = matcher.match([title], top_n=1)[0].matches[0].title
        assert top == expected, f"{title} -> {top}"


@needs_models
def test_result_shape_and_ordering(matcher):
    result = matcher.match(["data scientist"], top_n=5)[0]
    assert len(result.matches) == 5
    scores = [m.score for m in result.matches]
    assert scores == sorted(scores, reverse=True)
    assert 0.0 <= result.confidence <= 1.0
    assert result.confidence == result.matches[0].confidence


@needs_models
def test_confidence_is_not_saturated(matcher):
    """Before calibration every answer read 99%+, which made it useless."""
    result = matcher.match(["Chef de Cuisine"], top_n=5)[0]
    assert result.confidence < 0.95


@needs_models
def test_abstention_triggers_on_a_vague_title(matcher):
    matcher.abstain_below = 0.30
    assert matcher.match(["freelance"], top_n=5)[0].abstain


@needs_models
def test_empty_input_returns_nothing(matcher):
    assert matcher.match([]) == []
    assert matcher.match([""]) == []


@needs_models
def test_reranker_changes_the_ranking(matcher):
    with_rr = matcher.match(["Chef de Cuisine"], top_n=5, use_reranker=True)[0]
    without = matcher.match(["Chef de Cuisine"], top_n=5, use_reranker=False)[0]
    assert with_rr.matches[0].reranker_score != 0.0
    assert without.matches[0].reranker_score == 0.0


@needs_models
def test_skills_come_from_the_esco_graph(matcher):
    uri = matcher.match(["head chef"], top_n=1)[0].matches[0].uri
    skills = matcher.skills(uri, limit=5)
    if not skills:
        pytest.skip("ESCO relation files not present")
    assert all(s["relation"] == "essential" for s in skills)
    assert all(s["label"] for s in skills)


@needs_models
def test_skill_gap_counts_what_is_missing(matcher):
    uri = matcher.match(["head chef"], top_n=1)[0].matches[0].uri
    required = matcher.skills(uri)
    if not required:
        pytest.skip("ESCO relation files not present")
    gap = matcher.skill_gap(uri, [required[0]["label"]])
    assert gap["coverage"] > 0
    assert len(gap["covered"]) == 1
    assert len(gap["missing"]) == gap["required"] - 1


def test_internship_words_are_not_the_job():
    from src.cv_pipeline.match import clean_title
    assert clean_title("stage data scientist") == "data scientist"
    assert clean_title("Stage PFE - Data Scientist") == "Data Scientist"
    assert clean_title("Développeuse data stagiaire") == "Développeuse data"
    assert clean_title("stage de fin d'études développeur") == "développeur"
    assert clean_title("apprenti cuisinier") == "cuisinier"
    assert clean_title("stage PFE") == "" and clean_title("alternance") == ""
    # real jobs and English training titles are left alone
    assert clean_title("stage manager") == "stage manager"
    assert clean_title("Chief Financial Officer (CFO)") == "Chief Financial Officer (CFO)"
    assert clean_title("Data Science Intern") == "Data Science Intern"
