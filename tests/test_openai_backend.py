"""A hosted model in the OpenAI chat-completions format (Nemotron 3 Ultra on NVIDIA, OpenRouter...)."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.cv_pipeline import llm_http  # noqa: E402
from src.cv_pipeline.agent import CareerAgent  # noqa: E402
from src.cv_pipeline.reasoner import Reasoner  # noqa: E402

KEY = "nvapi-test-key"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setenv("REASONER_API_KEY", KEY)
    monkeypatch.setenv("REASONER_MAX_RPM", "10000")
    monkeypatch.setattr(llm_http.time, "sleep", lambda s: None)       # no real waiting in retries
    llm_http._calls.clear()


class Server:
    """Scripted answers; records every request body."""

    def __init__(self):
        self.requests, self.script = [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _go(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                if self.path.endswith("/models"):
                    status, payload = (200, {"data": [{"id": "nvidia/nemotron-3-ultra-550b-a55b"}]}) \
                        if self.headers.get("Authorization") == f"Bearer {KEY}" else (401, {})
                else:
                    status, payload = outer.script.pop(0) if outer.script else (200, {"choices": [{"message": {"content": "{}"}}]})
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                if status == 429:
                    self.send_header("Retry-After", "1")
                self.end_headers(); self.wfile.write(data)
            do_GET = do_POST = _go

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/v1/chat/completions"


def reply(content, tool_calls=None):
    message = {"role": "assistant", "content": content, **({"tool_calls": tool_calls} if tool_calls else {})}
    return 200, {"choices": [{"message": message}]}


@pytest.fixture
def server():
    s = Server()
    yield s
    s.httpd.shutdown()


def test_the_address_decides_the_backend():
    assert llm_http.is_openai("https://integrate.api.nvidia.com/v1/chat/completions")
    assert not llm_http.is_openai("http://127.0.0.1:11434/api/chat")


def test_a_yes_no_question_is_asked_with_thinking_off_and_the_key(server):
    server.script = [reply('{"demontre": true}')]
    r = Reasoner(model="nvidia/nemotron-3-ultra-550b-a55b", url=server.url)
    assert r.judge("J'ai entraîné un modèle de prévision.", "data science") is True
    sent = server.requests[0]
    assert sent["auth"] == f"Bearer {KEY}" and sent["path"] == "/v1/chat/completions"
    assert sent["body"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert sent["body"]["temperature"] == 0 and sent["body"]["seed"] == 0
    assert "demontre" in sent["body"]["messages"][-1]["content"]        # the schema is in the prompt


def test_a_reasoning_trace_and_fences_are_removed_before_the_reply_is_read(server):
    server.script = [reply('<think>je réfléchis…</think>\n```json\n{"demontre": false}\n```')]
    r = Reasoner(model="m", url=server.url)
    assert r.judge("phrase", "compétence") is False


def test_a_malformed_reply_counts_as_no_never_as_a_claim(server):
    server.script = [reply("Oui, bien sûr, elle le démontre.")]
    assert Reasoner(model="m", url=server.url).judge("phrase", "compétence") is None


def test_a_rate_limit_is_retried_then_succeeds(server):
    server.script = [(429, {"error": "slow down"}), (429, {"error": "slow down"}), reply('{"demontre": true}')]
    assert Reasoner(model="m", url=server.url).judge("phrase", "compétence") is True
    assert len(server.requests) == 3


def test_a_server_that_refuses_the_seed_is_asked_again_without_it(server):
    server.script = [(400, {"error": "unsupported parameter: seed"}), reply('{"demontre": true}')]
    assert Reasoner(model="m", url=server.url).judge("phrase", "compétence") is True
    assert "seed" in server.requests[0]["body"] and "seed" not in server.requests[1]["body"]


def test_a_wrong_key_is_an_error_not_an_endless_retry(server, monkeypatch):
    server.script = [(401, {"error": "bad key"})]
    with pytest.raises(RuntimeError, match="401"):
        Reasoner(model="m", url=server.url).generate("s", "u")
    assert len(server.requests) == 1


def test_availability_is_checked_on_the_models_list_with_the_key(server, monkeypatch):
    r = Reasoner(model="m", url=server.url)
    assert r.available() is True and server.requests[-1]["path"] == "/v1/models"
    monkeypatch.setenv("REASONER_API_KEY", "wrong")
    assert r.available() is False


def test_the_advisor_round_trip_keeps_tool_call_ids(server):
    call = {"id": "call_1", "type": "function", "function": {"name": "read_cv", "arguments": "{}"}}
    server.script = [reply("", [call]), reply("Voici ton analyse.")]

    class Extractor:
        labels_en = []
        reasoner = None

        def extract(self, text):
            class Found:
                skills, technologies, uris = [], [], []
            return Found()

    agent = CareerAgent(Extractor(), graph=None, matcher=None, model="m", url=server.url)
    run = agent.run("mon CV", "Que me manque-t-il ?")
    assert run.answer == "Voici ton analyse." and [c["tool"] for c in run.calls] == ["read_cv"]
    second = server.requests[1]["body"]["messages"]
    assistant = next(m for m in second if m["role"] == "assistant")
    tool = next(m for m in second if m["role"] == "tool")
    assert assistant["tool_calls"][0]["id"] == "call_1" and tool["tool_call_id"] == "call_1"
    assert "tool_name" not in tool                                       # Ollama-only field, refused by the API
    assert server.requests[0]["body"]["tools"]


def test_calls_are_spaced_under_the_rate_limit(monkeypatch):
    monkeypatch.setenv("REASONER_MAX_RPM", "2")
    waited = []
    monkeypatch.setattr(llm_http.time, "sleep", lambda s: (waited.append(s), llm_http._calls.clear()))
    for _ in range(3):
        llm_http._wait_for_slot()
    assert waited, "the third call within a minute must wait"


# ------------------------------------------------- deduction in one call
REQ = [{"uri": "u1", "label": "debug software"}, {"uri": "u2", "label": "data science"},
       {"uri": "u1", "label": "debug software"}]
PAIRS = [(REQ[0], "J'ai corrigé les bugs."), (REQ[1], "J'ai rédigé un guide."),
         (REQ[2], "J'ai débogué l'API.")]


def test_all_pairs_are_judged_in_one_call_and_one_per_requirement(server):
    server.script = [reply('{"demontre": [1, 3]}')]
    r = Reasoner(model="m", url=server.url)
    held = r.deduce_pairs(PAIRS)
    assert len(server.requests) == 1                                  # one call, not three
    assert [(d.uri, d.sentence) for d in held] == [("u1", "J'ai corrigé les bugs.")]


def test_a_number_that_was_never_offered_is_dropped(server):
    server.script = [reply('{"demontre": [2, 9, "x"]}')]
    r = Reasoner(model="m", url=server.url)
    held = r.deduce_pairs(PAIRS)
    assert [d.uri for d in held] == ["u2"] and r.last_rejected == 2


def test_an_unreadable_list_falls_back_to_pair_by_pair(server):
    server.script = [reply("je ne sais pas")] + [reply('{"demontre": false}')] * 3
    held = Reasoner(model="m", url=server.url).deduce_pairs(PAIRS)
    assert held == [] and len(server.requests) == 4


def test_the_batch_can_be_switched_off(server, monkeypatch):
    monkeypatch.setenv("REASONER_BATCH", "0")
    server.script = [reply('{"demontre": false}')] * 3
    Reasoner(model="m", url=server.url).deduce_pairs(PAIRS)
    assert len(server.requests) == 3


DEGRADED = (400, {"status": 400, "title": "Bad Request",
                  "detail": "Function id 'x': DEGRADED function cannot be invoked"})


@pytest.fixture
def no_down_models():
    llm_http._down.clear()
    yield
    llm_http._down.clear()


def test_a_degraded_model_hands_over_to_the_fallback(server, monkeypatch, no_down_models):
    monkeypatch.setenv("REASONER_FALLBACK_MODELS", "backup-a, backup-b")
    server.script = [DEGRADED, reply("ok from backup")]
    out = llm_http.chat(server.url, "main", [{"role": "user", "content": "hi"}])
    assert out["content"] == "ok from backup"
    assert [r["body"]["model"] for r in server.requests] == ["main", "backup-a"]
    assert llm_http.last_model == "backup-a"
    # the degraded model is skipped on the next call instead of being asked again
    server.requests.clear(); server.script = [reply("again")]
    llm_http.chat(server.url, "main", [{"role": "user", "content": "hi"}])
    assert [r["body"]["model"] for r in server.requests] == ["backup-a"]


def test_every_model_down_gives_one_clear_error(server, monkeypatch, no_down_models):
    monkeypatch.setenv("REASONER_FALLBACK_MODELS", "backup")
    server.script = [DEGRADED, DEGRADED]
    with pytest.raises(llm_http.ModelUnavailable, match="no model available"):
        llm_http.chat(server.url, "main", [{"role": "user", "content": "hi"}])


def test_an_ordinary_bad_request_does_not_switch_model(server, monkeypatch, no_down_models):
    monkeypatch.setenv("REASONER_FALLBACK_MODELS", "backup")
    server.script = [(400, {"detail": "messages: field required"})]
    with pytest.raises(RuntimeError, match="field required") as caught:
        llm_http.chat(server.url, "main", [{"role": "user", "content": "hi"}])
    assert not isinstance(caught.value, llm_http.ModelUnavailable)
    assert [r["body"]["model"] for r in server.requests] == ["main"]


def test_a_fallback_at_another_address_gets_no_key(server, monkeypatch, no_down_models):
    local = Server()
    try:
        monkeypatch.setenv("REASONER_FALLBACK_MODELS", f"qwen-local@{local.url}")
        server.script = [DEGRADED]
        local.script = [reply("local ok")]
        out = llm_http.chat(server.url, "main", [{"role": "user", "content": "hi"}])
        assert out["content"] == "local ok" and llm_http.last_model == "qwen-local"
        assert server.requests[0]["auth"] == f"Bearer {KEY}"
        assert local.requests[0]["auth"] is None                      # the key stays with its own host
        assert local.requests[0]["body"]["model"] == "qwen-local"
        assert local.requests[0]["body"]["reasoning_effort"] == "none"
    finally:
        local.httpd.shutdown()


def test_a_stopped_local_server_is_skipped_at_once(server, monkeypatch, no_down_models):
    import socket
    with socket.socket() as s:                                        # a port where nothing listens
        s.bind(("127.0.0.1", 0)); dead = s.getsockname()[1]
    monkeypatch.setenv("REASONER_FALLBACK_MODELS", f"qwen@http://127.0.0.1:{dead}/v1/chat/completions,backup")
    server.script = [DEGRADED, reply("backup ok")]
    out = llm_http.chat(server.url, "main", [{"role": "user", "content": "hi"}])
    assert out["content"] == "backup ok" and llm_http.last_model == "backup"


@pytest.mark.parametrize("extra", ["\n}", '\n\n{"a": {"b": "}"}}', "\nVoilà !"])
def test_what_follows_the_first_json_object_is_dropped(server, extra):
    answer = '{"a": {"b": "}"}}'                       # Nemotron 3.5 Super: a brace too many, or the object twice
    server.script = [(200, {"choices": [{"message": {"content": answer + extra}}]})]
    reply = llm_http.chat(server.url, "m", [{"role": "user", "content": "x"}], schema={"type": "object"})
    assert json.loads(reply["content"]) == {"a": {"b": "}"}}


def test_a_plain_text_answer_and_a_cut_object_are_left_alone():
    assert llm_http.first_json("Bonjour") == "Bonjour"
    assert llm_http.first_json('{"a": [1, 2') == '{"a": [1, 2'
