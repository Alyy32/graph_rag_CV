"""Tests for the ESCO knowledge-graph layer.

The CSV backend is always exercised. The Neo4j tests skip themselves when the
database is not running, and the parity tests check that both backends answer
the same questions identically -- which is what makes the fallback safe.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.graph import EscoGraph, RELATIONS_CSV, SKILLS_CSV  # noqa: E402

HEAD_CHEF = "http://data.europa.eu/esco/occupation/01484951-15e6-4b88-a20f-1201868d36a0"

needs_csv = pytest.mark.skipif(
    not (SKILLS_CSV.exists() and RELATIONS_CSV.exists()),
    reason="ESCO CSV export not present")


@pytest.fixture(scope="module")
def csv_graph():
    with EscoGraph(prefer_neo4j=False) as graph:
        yield graph


@pytest.fixture(scope="module")
def neo_graph():
    graph = EscoGraph(prefer_neo4j=True)
    if graph.backend != "neo4j":
        graph.close()
        pytest.skip(f"Neo4j unreachable ({graph.neo4j_error})")
    yield graph
    graph.close()


# ------------------------------------------------------------------- fallback
def test_csv_backend_is_reported_when_neo4j_is_off():
    with EscoGraph(prefer_neo4j=False) as graph:
        assert graph.backend == "csv"


def test_bad_credentials_fall_back_instead_of_raising():
    """A stopped database must degrade to CSV, never break the app."""
    with EscoGraph(uri="bolt://127.0.0.1:1", user="x", password="y", timeout=1.0) as graph:
        assert graph.backend == "csv"
        assert graph.neo4j_error


# ------------------------------------------------------------------ csv queries
@needs_csv
def test_skills_are_essential_and_labelled(csv_graph):
    skills = csv_graph.skills(HEAD_CHEF)
    assert skills
    assert all(s["relation"] == "essential" for s in skills)
    assert all(s["label"] for s in skills)


@needs_csv
def test_skills_limit(csv_graph):
    assert len(csv_graph.skills(HEAD_CHEF, limit=5)) == 5


@needs_csv
def test_unknown_occupation_returns_nothing(csv_graph):
    assert csv_graph.skills("http://example.invalid/nope") == []
    assert csv_graph.related_occupations("http://example.invalid/nope") == []


@needs_csv
def test_skill_gap_arithmetic(csv_graph):
    required = csv_graph.skills(HEAD_CHEF)
    gap = csv_graph.skill_gap(HEAD_CHEF, [required[0]["label"]])
    assert gap["required"] == len(required)
    assert len(gap["covered"]) == 1
    assert len(gap["missing"]) == len(required) - 1
    assert gap["coverage"] == pytest.approx(1 / len(required), abs=1e-3)


@needs_csv
def test_skill_gap_with_nothing_held(csv_graph):
    gap = csv_graph.skill_gap(HEAD_CHEF, [])
    assert gap["coverage"] == 0.0
    assert len(gap["missing"]) == gap["required"]


@needs_csv
def test_related_occupations_are_ranked_and_exclude_self(csv_graph):
    related = csv_graph.related_occupations(HEAD_CHEF, limit=6)
    assert related
    assert all(r["uri"] != HEAD_CHEF for r in related)
    scores = [r["jaccard"] for r in related]
    assert scores == sorted(scores, reverse=True)
    assert all(0.0 < r["jaccard"] <= 1.0 for r in related)
    assert all(r["title"] for r in related)


@needs_csv
def test_related_occupations_are_plausible(csv_graph):
    """head chef should sit next to other kitchen jobs, not to bus drivers."""
    titles = " ".join(r["title"].lower()
                      for r in csv_graph.related_occupations(HEAD_CHEF, limit=5))
    assert any(word in titles for word in ("chef", "cook", "pastry", "restaurant"))


# ------------------------------------------------------------------- neo4j
def test_neo4j_graph_is_fully_populated(neo_graph):
    stats = neo_graph.stats()
    assert stats["backend"] == "neo4j"
    assert stats["occupations"] == 3039
    assert stats["skills"] > 10000
    assert stats["relations"] > 100000


def test_neo4j_skills_are_essential(neo_graph):
    skills = neo_graph.skills(HEAD_CHEF)
    assert skills
    assert all(s["relation"] == "essential" for s in skills)


# ------------------------------------------------------------------- parity
def test_same_skills_from_both_backends(neo_graph, csv_graph):
    assert sorted(s["uri"] for s in neo_graph.skills(HEAD_CHEF)) == \
           sorted(s["uri"] for s in csv_graph.skills(HEAD_CHEF))


def test_same_skill_gap_from_both_backends(neo_graph, csv_graph):
    held = [s["label"] for s in csv_graph.skills(HEAD_CHEF, limit=3)]
    a, b = neo_graph.skill_gap(HEAD_CHEF, held), csv_graph.skill_gap(HEAD_CHEF, held)
    assert a["coverage"] == b["coverage"]
    assert a["required"] == b["required"]
    assert sorted(s["uri"] for s in a["missing"]) == sorted(s["uri"] for s in b["missing"])


def test_same_neighbours_from_both_backends(neo_graph, csv_graph):
    """The importance filter must apply to every leg of the two-hop query;
    when it did not, Neo4j and the CSV disagreed on the ranking."""
    a = neo_graph.related_occupations(HEAD_CHEF, limit=6)
    b = csv_graph.related_occupations(HEAD_CHEF, limit=6)
    assert [r["uri"] for r in a] == [r["uri"] for r in b]
    assert [r["jaccard"] for r in a] == [r["jaccard"] for r in b]
    assert [r["shared"] for r in a] == [r["shared"] for r in b]


def test_same_occupations_for_skills_from_both_backends(neo_graph, csv_graph):
    skills = [s["uri"] for s in csv_graph.skills(HEAD_CHEF, limit=5)]
    a = neo_graph.occupations_for_skills(skills, limit=5)
    b = csv_graph.occupations_for_skills(skills, limit=5)
    assert [r["matched"] for r in a] == [r["matched"] for r in b]
