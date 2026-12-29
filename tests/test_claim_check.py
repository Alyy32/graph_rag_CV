from src.cv_pipeline.claim_check import ClaimGraph, check_claim

SQL, PY, DASH, ML = "skill/sql", "skill/python", "skill/dashboards", "skill/ml"
GRAPH = ClaimGraph(related={SQL: {PY}, PY: {SQL}},
                   parents={ML: {"group/ai"}, "skill/nlp": {"group/ai"}})


def verdict(skills, cv, cos=(0.2,), **kw):
    return check_claim("Je maîtrise ceci.", skills, set(cv), list(cos), GRAPH, **kw)


def test_claim_held_by_the_cv_is_not_flagged():
    assert not verdict([(SQL, 0.9)], [SQL]).flagged


def test_claim_absent_from_the_cv_is_flagged():
    v = verdict([(DASH, 0.9)], [SQL, PY])
    assert v.flagged and v.uncovered == [DASH]


def test_related_competence_covers_the_claim():
    assert not verdict([(PY, 0.9)], [SQL]).flagged
    assert verdict([(PY, 0.9)], [SQL], level="exact").flagged


def test_same_parent_group_covers_only_at_parent_level():
    assert verdict([("skill/nlp", 0.9)], [ML], level="related").flagged
    assert not verdict([("skill/nlp", 0.9)], [ML], level="parent").flagged


def test_unsure_link_is_not_a_claim():
    v = verdict([(DASH, 0.3)], [SQL])
    assert not v.flagged and v.claimed == []


def test_sentence_a_cv_line_already_says_is_never_flagged():
    assert not verdict([(DASH, 0.9)], [SQL], cos=(0.95,)).flagged


def test_nothing_linked_means_not_checkable_not_flagged():
    assert not verdict([], [SQL]).flagged
