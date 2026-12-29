"""Tests for CV skill extraction and the gap against a target occupation.

The lexicon tier needs no model and is always exercised. The semantic tier and
the graph expansion skip themselves when the models or Neo4j are absent.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.graph import EscoGraph  # noqa: E402
from src.cv_pipeline.skills import (  # noqa: E402
    SKILLS_CSV, TRANSVERSAL_DEMAND, SkillExtractor, build_lexicon, fold,
    load_skill_rows,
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
def test_three_letter_skills_count_in_a_skills_section(extractor):
    """CSS, SQL, Git and PHP used to be dropped without a word."""
    found = extractor.extract("COMPÉTENCES\nHTML, CSS, SQL, Git, PHP\n", False).skills
    labels = {s.label for s in found}
    assert {"CSS", "PHP", "database management systems",
            "tools for software configuration management"} <= labels
    assert {"web programming", "use markup languages"} <= labels      # HTML names both


@needs_data
def test_three_letter_words_in_prose_are_not_skills(extractor):
    text = "EXPÉRIENCE\nMoniteur de ski, puis tri du SAP des pins et du GPS avec Git\n"
    assert not extractor.extract(text, False).skills
    listed = extractor.extract("COMPÉTENCES\nEntretien des pistes de ski\n", False).skills
    assert "ski" not in {s.label for s in listed}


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
    # every requirement lands in exactly one bucket. `plausible` is the third,
    # and leaving it out of this sum let the test pass only while that tier
    # happened to find nothing.
    buckets = (len(gap["covered"]) + len(gap["plausible"])
               + len(gap["deduced"]) + len(gap["missing"]))
    assert buckets == gap["required"]
    assert gap["coverage"] == pytest.approx(len(gap["covered"]) / gap["required"], abs=1e-3)
    assert gap["coverage_with_plausible"] == pytest.approx(
        (len(gap["covered"]) + len(gap["plausible"])) / gap["required"], abs=1e-3)
    assert gap["coverage_with_plausible"] >= gap["coverage"]


@needs_data
def test_plausible_tier_is_evidenced_and_separate(extractor, neo_graph):
    """Anything inferred from a sentence must quote that sentence, and must not
    be counted as certain -- a skill wrongly marked as held hides a real gap."""
    result = extractor.extract(CV, False)
    gap = extractor.gap_against(neo_graph, SOFTWARE_DEVELOPER, result, hops=1)
    if not gap["required"]:
        pytest.skip("software developer URI not in this ESCO build")
    for entry in gap["plausible"]:
        assert entry["via"] == "evidence"
        assert entry["because"] and entry["because"][0].strip()
        assert 0.0 <= entry["score"] <= 1.0
    certain = {c["uri"] for c in gap["covered"]}
    assert not (certain & {p["uri"] for p in gap["plausible"]})


# -------------------------------------------------------------- activity tier
#
# The gate is two signals and the order they apply in is the point: the
# retriever's cosine vetoes sentences that resemble nothing in ESCO, and only
# what survives is worth a cross-encoder forward pass. A stub linker lets that
# logic be tested without loading a 470 MB checkpoint.
class StubLinker:
    """Scripted cross-encoder: records what it was asked, returns fixed logits."""

    def __init__(self, logits):
        self.logits = numpy.asarray(logits, dtype=numpy.float32)
        self.asked = []

    @property
    def present(self):
        return True

    def rank(self, sentences, candidates, labels):
        self.asked.append(list(sentences))
        return self.logits[:len(sentences)]


def _fake_similarity(extractor, best_per_sentence):
    """Make extractor.similarity return a matrix with chosen top cosines."""
    width = len(extractor.uris)
    matrix = numpy.full((len(best_per_sentence), width), 0.1, dtype=numpy.float32)
    for row, best in enumerate(best_per_sentence):
        matrix[row, row] = best              # sentence i prefers skill i
        matrix[row, row + 1] = best - 0.05   # a runner-up, so the pool is real
    extractor.similarity = lambda texts, batch_size=32: matrix[:len(texts)]
    extractor._embeddings = numpy.zeros((width, 2), dtype=numpy.float32)


@needs_data
def test_cosine_floor_runs_before_the_linker():
    """A sentence below the floor must never reach the cross-encoder."""
    extractor = SkillExtractor(linker=None)
    _fake_similarity(extractor, [0.90, 0.30])
    # one confident row is enough: only the first sentence should be ranked
    stub = StubLinker([[9.0] + [0.0] * 19])
    extractor.linker = stub
    extractor.linker_cosine_floor = 0.60
    extractor.linker_threshold = 0.95

    linked = extractor.link_sentences(["clears the floor", "does not"])

    assert stub.asked == [["clears the floor"]], "the floor must filter first"
    assert [sentence for sentence, _, _, _ in linked] == ["clears the floor"]
    assert all(scorer == "linker" for _, _, _, scorer in linked)


@needs_data
def test_probability_threshold_refuses_an_unconvinced_pick():
    """Clearing the floor is not enough: the linker must also commit."""
    extractor = SkillExtractor(linker=None)
    _fake_similarity(extractor, [0.90])
    # twenty near-equal logits -> a softmax close to 1/20, far below 0.95
    extractor.linker = StubLinker([[1.0] * 20])
    extractor.linker_cosine_floor = 0.60
    extractor.linker_threshold = 0.95

    assert extractor.link_sentences(["plausible but ambiguous"]) == []


@needs_data
def test_linker_none_falls_back_to_the_cosine():
    """Without a checkpoint the tier still works, on the measured cosine gate."""
    extractor = SkillExtractor(linker=None)
    _fake_similarity(extractor, [0.90, 0.30])
    extractor.sentence_threshold = 0.70

    linked = extractor.link_sentences(["well above", "well below"])

    assert [sentence for sentence, _, _, _ in linked] == ["well above"]
    assert all(scorer == "cosine" for _, _, _, scorer in linked)


@needs_data
def test_a_broken_linker_degrades_instead_of_raising():
    """A corrupt checkpoint must cost accuracy, not the whole extraction."""
    class Exploding:
        present = True

        def rank(self, *args, **kwargs):
            raise RuntimeError("checkpoint is corrupt")

    extractor = SkillExtractor(linker=None)
    _fake_similarity(extractor, [0.90])
    extractor.linker = Exploding()
    extractor.sentence_threshold = 0.70

    linked = extractor.link_sentences(["well above the cosine gate"])

    assert len(linked) == 1
    assert linked[0][3] == "cosine"
    assert extractor.linker is None, "a failed linker should be dropped"


@needs_data
def test_link_sentences_is_quiet_without_an_encoder():
    """No embeddings means no activity tier, not a crash."""
    assert SkillExtractor(linker=None).link_sentences(["anything at all"]) == []


def test_softmax_rows_are_distributions():
    from src.cv_pipeline.skill_linker import softmax
    rows = softmax(numpy.array([[1.0, 2.0, 3.0], [0.0, 0.0, 0.0]]), axis=1)
    assert rows.shape == (2, 3)
    assert numpy.allclose(rows.sum(axis=1), 1.0)
    assert rows[0, 2] > rows[0, 0]
    assert numpy.allclose(rows[1], 1 / 3)


def test_softmax_survives_large_logits():
    """Shifting by the row max is what keeps this from overflowing to nan."""
    from src.cv_pipeline.skill_linker import softmax
    rows = softmax(numpy.array([[1000.0, 999.0, -1000.0]]), axis=1)
    assert numpy.isfinite(rows).all()
    assert numpy.allclose(rows.sum(), 1.0)


@needs_data
def test_transversal_requirements_are_scoped_out(extractor, neo_graph):
    """The headline should measure what defines the job, not ESCO boilerplate.

    `software developer` essentially requires `perform scientific research`
    (153 occupations) and `technical drawings` (106). Counting those against a
    student inflates the denominator with skills no CV matcher will ever find.
    """
    everything = extractor.gap_against(neo_graph, SOFTWARE_DEVELOPER,
                                       extractor.extract(CV, False), scope="all")
    core = extractor.gap_against(neo_graph, SOFTWARE_DEVELOPER,
                                 extractor.extract(CV, False), scope="core")
    if not everything["required"]:
        pytest.skip("software developer URI not in this ESCO build")

    assert core["required_all"] == everything["required"]
    assert core["required"] <= everything["required"]
    assert len(core["transversal"]) == everything["required"] - core["required"]
    # every bucket still accounts for exactly the scoped requirements
    assert (len(core["covered"]) + len(core["plausible"])
            + len(core["deduced"]) + len(core["missing"])) == core["required"]


@needs_data
def test_demand_separates_boilerplate_from_core(neo_graph):
    """The scoping signal is computed from the graph, not from a word list."""
    demand = neo_graph.skill_demand()
    assert len(demand) > 10_000
    # a skill every kind of job wants vs one that names a technique
    generic = [n for label, n in
               ((l, n) for l, n in _demand_by_label(neo_graph, demand).items())
               if "professional development" in label]
    assert not generic or generic[0] > TRANSVERSAL_DEMAND


def _demand_by_label(graph, demand):
    rows = graph.skills(SOFTWARE_DEVELOPER, relation="essential")
    return {r["label"].lower(): demand.get(r["uri"], 0) for r in rows}
