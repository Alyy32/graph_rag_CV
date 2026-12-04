"""A model hosted elsewhere: the access key is sent on every call, and the address is honoured."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.cv_pipeline.reasoner import Reasoner, auth_headers, is_remote  # noqa: E402

KEY = "secret-key-for-the-test"


@pytest.fixture
def remote_model():
    """A server that behaves like the Kaggle relay: 401 without the key, a model with it."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            seen.append((self.command, self.path, self.headers.get("Authorization")))
            if self.headers.get("Authorization") != f"Bearer {KEY}":
                self.send_response(401); self.send_header("Content-Length", "0"); self.end_headers(); return
            if self.path == "/api/tags":
                body = {"models": [{"name": "qwen3.5:27b"}]}
            else:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = {"message": {"content": json.dumps({"demontre": True})}}
            data = json.dumps(body).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
            self.wfile.write(data)
        do_GET = do_POST = _answer

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/api/chat", seen
    server.shutdown()


def test_the_key_goes_with_every_call(remote_model, monkeypatch):
    url, seen = remote_model
    monkeypatch.setenv("REASONER_API_KEY", KEY)
    reasoner = Reasoner(model="qwen3.5:27b", url=url)
    assert reasoner.available() is True
    assert reasoner.judge("J'ai entraîné un modèle de prévision.", "data science") is True
    assert {entry[2] for entry in seen} == {f"Bearer {KEY}"}


def test_without_the_key_the_model_is_not_reachable_and_nothing_is_claimed(remote_model, monkeypatch):
    url, _ = remote_model
    monkeypatch.delenv("REASONER_API_KEY", raising=False)
    reasoner = Reasoner(model="qwen3.5:27b", url=url)
    assert reasoner.available() is False                       # the platform then runs without deduction
    with pytest.raises(Exception):
        reasoner.judge("phrase", "compétence")


def test_no_key_means_no_header(monkeypatch):
    monkeypatch.delenv("REASONER_API_KEY", raising=False)
    assert auth_headers() == {}
    monkeypatch.setenv("REASONER_API_KEY", "abc")
    assert auth_headers() == {"Authorization": "Bearer abc"}


def test_remote_means_not_on_this_machine():
    assert not is_remote("http://127.0.0.1:11434/api/chat")
    assert not is_remote("http://localhost:11434/api/chat")
    assert is_remote("https://random-words.trycloudflare.com/api/chat")


def test_the_agent_sends_the_key_too(remote_model, monkeypatch):
    url, seen = remote_model
    monkeypatch.setenv("REASONER_API_KEY", KEY)
    from src.cv_pipeline.agent import CareerAgent

    class Extractor:
        labels_en = []
        reasoner = None

    agent = CareerAgent(Extractor(), graph=None, matcher=None, model="qwen3.5:27b", url=url)
    assert agent._ollama_chat([{"role": "user", "content": "bonjour"}])["content"]
    assert seen[-1][2] == f"Bearer {KEY}"
