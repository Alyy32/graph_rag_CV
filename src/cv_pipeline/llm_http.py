"""Talking to a hosted model in the OpenAI chat-completions format (NVIDIA, OpenRouter, vLLM...).

The platform was written for Ollama's /api/chat. Hosted models -- Nemotron 3 Ultra
on NVIDIA's free endpoint, for instance -- speak the OpenAI format instead, so a
second client lives here. Which one is used follows from the address: one ending in
`/chat/completions` is OpenAI-style, anything else is Ollama.

    REASONER_URL=https://integrate.api.nvidia.com/v1/chat/completions
    REASONER_MODEL=nvidia/nemotron-3-ultra-550b-a55b
    REASONER_API_KEY=...            (in .env only)

What a hosted free endpoint changes, and how it is handled:

  * It can refuse with 429 (rate limit) or fail with a 5xx: retried with the wait the
    server asks for, at most MAX_ATTEMPTS times, and calls are spaced to stay under
    REASONER_MAX_RPM (default 30) so the limit is rarely hit at all.
  * Structured output (a JSON schema that makes a bad reply impossible) is not
    documented for every hosted model, so it is not relied on: the schema is put in
    the prompt, and the reply is parsed and validated afterwards. A reply that does
    not have the allowed shape counts as "no" -- the same safe direction as before.
  * A reasoning model thinks by default. For the short yes/no and letter tasks that
    is slow and pointless, so thinking is switched off (REASONER_THINK=1 turns it on),
    and any <think>...</think> that still comes back is removed.
  * Temperature 0 and a seed are requested; if the server rejects the seed, the call
    is repeated without it. A hosted model cannot promise bit-identical answers, so
    reproducibility has to be measured with repeats, not assumed.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque

from src.cv_pipeline.reasoner import auth_headers

MAX_ATTEMPTS = 5
RETRY_STATUSES = (429, 500, 502, 503, 504)
_calls: deque = deque()
_lock = threading.Lock()


def is_openai(url: str) -> bool:
    """True when the address is an OpenAI-style chat-completions endpoint."""
    return (url or "").rstrip("/").endswith("/chat/completions")


def base_of(url: str) -> str:
    return url.rstrip("/").removesuffix("/chat/completions")


def thinking_enabled() -> bool:
    return os.environ.get("REASONER_THINK", "0").lower() in ("1", "true", "yes")


def _wait_for_slot():
    """Space the calls so no more than REASONER_MAX_RPM start in any minute."""
    limit = int(os.environ.get("REASONER_MAX_RPM", "30"))
    while True:
        with _lock:
            now = time.monotonic()
            while _calls and now - _calls[0] > 60:
                _calls.popleft()
            if len(_calls) < limit:
                _calls.append(now)
                return
            wait = 60 - (now - _calls[0])
        time.sleep(max(0.2, wait))


def clean(text: str) -> str:
    """The answer without a reasoning trace and without a ```json fence."""
    text = text or ""
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    text = re.sub(r"(?is)<think>.*?</think>", "", text)
    fenced = re.search(r"(?s)```(?:json)?\s*(.*?)```", text)
    return (fenced.group(1) if fenced else text).strip()


def with_schema(messages: list, schema: dict | None) -> list:
    """Put the allowed reply shape in the prompt, since it cannot be forced."""
    if not schema:
        return messages
    note = ("\n\nRéponds uniquement par un objet JSON valide, sans aucun texte autour, "
            "conforme à ce schéma JSON :\n" + json.dumps(schema, ensure_ascii=False))
    out = [dict(m) for m in messages]
    for message in reversed(out):
        if message["role"] == "user":
            message["content"] = (message.get("content") or "") + note
            break
    return out


def _post(url: str, body: dict, timeout: float) -> dict:
    last_error = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _wait_for_slot()
        request = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json", **auth_headers()})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            last_error = f"HTTP {error.code}: {detail}"
            if error.code in (400, 422) and "seed" in body and "seed" in detail.lower():
                body = {k: v for k, v in body.items() if k != "seed"}      # this server refuses a seed
                continue
            if error.code in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
                wait = error.headers.get("Retry-After")
                time.sleep(min(float(wait), 60) if (wait or "").replace(".", "", 1).isdigit() else 2 ** attempt)
                continue
            raise RuntimeError(last_error) from error
        except urllib.error.URLError as error:
            last_error = f"network: {error.reason}"
            if attempt < MAX_ATTEMPTS:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(last_error) from error
    raise RuntimeError(last_error or "no answer")


def chat(url: str, model: str, messages: list, *, schema: dict | None = None, tools: list | None = None,
         max_tokens: int = 4096, think: bool | None = None, timeout: float = 600) -> dict:
    """One chat-completions call. Returns the assistant message: {role, content, tool_calls?}."""
    body = {"model": model, "messages": with_schema(messages, schema), "temperature": 0, "seed": 0,
            "max_tokens": max_tokens, "stream": False,
            "chat_template_kwargs": {"enable_thinking": thinking_enabled() if think is None else think}}
    if tools:
        body["tools"] = tools
    reply = _post(url, body, timeout)
    message = (reply.get("choices") or [{}])[0].get("message") or {}
    out = {"role": "assistant", "content": clean(message.get("content") or "")}
    if message.get("tool_calls"):
        out["tool_calls"] = message["tool_calls"]          # ids and string arguments, as the API wants them back
    return out


def available(url: str) -> bool:
    """The endpoint answers and the key is accepted: GET /models, which costs no generation."""
    try:
        request = urllib.request.Request(base_of(url) + "/models", headers=auth_headers())
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200
    except Exception:                                    # noqa: BLE001 - absence is an answer
        return False
