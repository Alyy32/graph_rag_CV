"""The deduction stage's guard: what the model is allowed to say.

No model is started here. The point of the design is that the model's reply is
untrusted text and everything downstream of it is pure parsing, so the parsing
is what needs testing -- and it can be tested exhaustively, offline, in
milliseconds.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.reasoner import Reasoner  # noqa: E402


def parse(raw, n_req=5, n_sent=3):
    return Reasoner.parse(raw, n_req, n_sent)


def test_well_formed_pairs_are_kept():
    kept, rejected = parse('[{"c": 0, "p": 1}, {"c": 4, "p": 2}]')
    assert kept == [(0, 1), (4, 2)]
    assert rejected == 0


def test_an_index_the_prompt_never_offered_is_dropped():
    """The whole safety argument rests on this: the model cannot name a skill,
    only point at one, and a pointer out of range points at nothing."""
    kept, rejected = parse('[{"c": 99, "p": 0}, {"c": 1, "p": 77}, {"c": 2, "p": 0}]')
    assert kept == [(2, 0)]
    assert rejected == 2


def test_negative_indices_are_dropped():
    kept, rejected = parse('[{"c": -1, "p": 0}]')
    assert kept == []
    assert rejected == 1


def test_one_claim_per_requirement():
    kept, rejected = parse('[{"c": 1, "p": 0}, {"c": 1, "p": 2}]')
    assert kept == [(1, 0)]
    assert rejected == 1


def test_prose_around_the_json_is_tolerated():
    kept, _ = parse('Voici ma réponse :\n[{"c": 3, "p": 1}]\nJ\'espère que cela aide.')
    assert kept == [(3, 1)]


def test_a_refusal_or_empty_answer_yields_nothing():
    for raw in ("[]", "", "Je ne peux pas répondre.", "null", "{}"):
        kept, _ = parse(raw)
        assert kept == []


def test_truncated_json_still_yields_its_complete_pairs():
    """A reply cut off by the token limit must not lose what it did say, nor
    invent the rest."""
    kept, _ = parse('[{"c": 0, "p": 0}, {"c": 2, "p": 1}, {"c": 3, "p":')
    assert kept == [(0, 0), (2, 1)]


def test_garbage_never_raises():
    for raw in ("[[[", '{"c": "a", "p": "b"}', '[{"x": 1}]', '[1, 2, 3]'):
        kept, rejected = parse(raw)
        assert kept == []
        assert rejected >= 0


def test_deduce_without_candidates_does_not_call_the_model():
    class Exploding(Reasoner):
        def generate(self, system, user):
            raise AssertionError("should not have been called")

    assert Exploding().deduce([], ["une phrase"]) == []
    assert Exploding().deduce([{"uri": "u", "label": "l"}], []) == []
