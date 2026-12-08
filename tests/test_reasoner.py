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


# --------------------------------------------------------- the Haiku backend
#
# The API is never called here. What must hold is that a different backend
# cannot widen what the model may say: its reply goes through the same parser,
# and an out-of-range index from Haiku is dropped exactly as one from qwen is.

class _FakeBlock:
    def __init__(self, text):
        self.type = "text"
        self.text = text


class _FakeMessage:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]


class _FakeMessages:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeMessage(self.reply)


class _FakeClient:
    def __init__(self, reply):
        self.messages = _FakeMessages(reply)


def _haiku_with(reply, monkeypatch):
    from src.cv_pipeline.reasoner import AnthropicReasoner
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-real-key")
    reasoner = AnthropicReasoner()
    reasoner._client = _FakeClient(reply)
    return reasoner


def test_haiku_backend_needs_a_key_and_reports_it(monkeypatch):
    from src.cv_pipeline.reasoner import AnthropicReasoner
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert AnthropicReasoner().available() is False
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert AnthropicReasoner().available() is True


def test_haiku_reply_goes_through_the_same_guard(monkeypatch):
    """An index Haiku invents is dropped, same as a qwen one."""
    reasoner = _haiku_with('[{"c": 0, "p": 1}, {"c": 9, "p": 0}]', monkeypatch)
    reqs = [{"uri": "u0", "label": "data science"},
            {"uri": "u1", "label": "statistics"}]
    out = reasoner.deduce(reqs, ["une phrase", "j'ai entraîné un modèle"])
    assert [d.uri for d in out] == ["u0"]
    assert out[0].sentence == "j'ai entraîné un modèle"
    assert reasoner.last_rejected == 1


def test_haiku_is_called_with_the_pinned_model_and_no_sampling(monkeypatch):
    """No temperature/top_p/top_k: the API rejects them for this model, and a
    stray sampling argument would be a 400 in production, not a test failure."""
    reasoner = _haiku_with("[]", monkeypatch)
    reasoner.deduce([{"uri": "u0", "label": "x"}], ["s"])
    call = reasoner._client.messages.calls[-1]
    assert call["model"] == "claude-haiku-5-5"
    for forbidden in ("temperature", "top_p", "top_k"):
        assert forbidden not in call


def test_an_api_failure_yields_no_claims_not_a_crash(monkeypatch):
    """A failed call must mean 'missing', never 'held'."""
    class Broken:
        class messages:
            @staticmethod
            def create(**kwargs):
                raise RuntimeError("network down")

    from src.cv_pipeline.reasoner import AnthropicReasoner
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    reasoner = AnthropicReasoner()
    reasoner._client = Broken()
    assert reasoner.deduce([{"uri": "u", "label": "l"}], ["s"]) == []


# ------------------------------------------------------------ pair judging
#
# The framing the pipeline uses: one yes/no per (sentence, requirement) pair.
# What the model may say shrinks to a single boolean, so the guard is whether
# anything other than exactly that shape is ever read as "yes".

def test_only_a_true_boolean_counts_as_yes():
    read = Reasoner.read_verdict
    assert read('{"demontre": true}') is True
    assert read('{"demontre": false}') is False
    # anything that is not the one allowed shape is not a yes
    for raw in ('{"demontre": "true"}', '{"demontre": 1}', '{"yes": true}',
                'oui', '', '{}', '[true]', 'true'):
        assert read(raw) is None


def test_prose_around_the_verdict_is_tolerated():
    assert Reasoner.read_verdict('Réponse : {"demontre": true} voilà') is True


class _Scripted(Reasoner):
    """A reasoner whose model answers from a script, never from a network."""

    def __init__(self, answers):
        super().__init__(url="http://127.0.0.1:11434/api/chat")   # pair by pair, whatever .env says
        self.answers = list(answers)
        self.asked = []

    def generate(self, system, user):
        self.asked.append(user)
        return self.answers.pop(0)


def test_deduce_pairs_keeps_only_yes_and_counts_malformed():
    reqs = [{"uri": "u0", "label": "data science"},
            {"uri": "u1", "label": "statistics"},
            {"uri": "u2", "label": "cooking"}]
    pairs = [(reqs[0], "j'ai entraîné un modèle"),
             (reqs[1], "j'ai entraîné un modèle"),
             (reqs[2], "j'ai entraîné un modèle")]
    reasoner = _Scripted(['{"demontre": true}', 'peut-être', '{"demontre": false}'])
    out = reasoner.deduce_pairs(pairs)
    assert [d.uri for d in out] == ["u0"]
    assert reasoner.last_judged == 3
    assert reasoner.last_rejected == 1


def test_a_requirement_is_judged_once_held():
    """Once a requirement is evidenced, later pairs for it are not asked."""
    req = {"uri": "u0", "label": "data science"}
    reasoner = _Scripted(['{"demontre": true}', '{"demontre": true}'])
    out = reasoner.deduce_pairs([(req, "phrase A"), (req, "phrase B")])
    assert len(out) == 1 and out[0].sentence == "phrase A"
    assert len(reasoner.asked) == 1


def test_judging_a_pair_never_leaves_thinking_on_by_accident():
    """judge() turns thinking off for its short question and restores the
    caller's setting afterwards."""
    reasoner = _Scripted(['{"demontre": false}'])
    assert reasoner.think is None
    reasoner.judge("phrase", "compétence")
    assert reasoner.think is None


def test_a_failed_call_stops_deduction_without_claims():
    class Down(Reasoner):
        def generate(self, system, user):
            raise OSError("connection refused")

    req = {"uri": "u0", "label": "x"}
    assert Down().deduce_pairs([(req, "s"), (req, "t")]) == []
