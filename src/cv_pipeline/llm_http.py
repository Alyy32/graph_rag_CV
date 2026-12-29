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
  * A hosted model can be switched off by its host for hours (NVIDIA answers 400
    "DEGRADED function cannot be invoked"). Retrying does not help, so the call moves
    to the next model of REASONER_FALLBACK_MODELS (comma-separated). A bare name uses
    the same address and key; `name@address` uses another OpenAI-style address with no
    key -- e.g. Ollama on this PC: qwen3.5:9b-8k@http://127.0.0.1:11434/v1/chat/completions
    (the API key is only ever sent to REASONER_URL). A model found down -- or an address
    where nothing listens -- is skipped for DOWN_SECONDS, then tried again; the log says
    which model answered. Every answer's model is in `last_model`.
"""
from __future__ import annotations

import json
import logging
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
log = logging.getLogger(__name__)

DOWN_SECONDS = 300
# what a host says when the model itself cannot be used, as opposed to a bad request
_UNAVAILABLE = re.compile(r"degraded|cannot be invoked|function .* not found|model .* (?:not found|does not exist)"
                          r"|no longer available|not available|is unavailable", re.I)
_down: dict[str, float] = {}               # model -> time it was found down
last_model = ""                            # the model that gave the latest answer


class ModelUnavailable(RuntimeError):
    """The host refuses this model as a whole (switched off, degraded, removed)."""


def fallback_models(url: str = "") -> list[tuple[str, str]]:
    """(model, address) pairs from REASONER_FALLBACK_MODELS; a bare name keeps `url`."""
    out = []
    for entry in os.environ.get("REASONER_FALLBACK_MODELS", "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        name, sep, address = entry.rpartition("@")
        out.append((name.strip(), address.strip()) if sep and address.strip().startswith("http") else (entry, url))
    return out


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


def first_json(text: str) -> str:
    """The first complete JSON object of an answer, without what follows it.

    Nemotron 3.5 Super often closes one brace too many, or writes the same object twice: the
    first one is complete and right, the whole is not JSON. No complete object: unchanged."""
    start = text.find("{")
    if start == -1:
        return text
    try:
        _, end = json.JSONDecoder().raw_decode(text, start)
    except ValueError:
        return text
    return text[start:end]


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


def _post(url: str, body: dict, timeout: float, with_key: bool = True) -> dict:
    last_error = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _wait_for_slot()
        request = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     **(auth_headers() if with_key else {})})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            last_error = f"HTTP {error.code}: {detail}"
            if error.code in (400, 422) and "seed" in body and "seed" in detail.lower():
                body = {k: v for k, v in body.items() if k != "seed"}      # this server refuses a seed
                continue
            if error.code in (400, 404, 410, 503) and _UNAVAILABLE.search(detail):
                raise ModelUnavailable(last_error) from error
            if error.code in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
                wait = error.headers.get("Retry-After")
                time.sleep(min(float(wait), 60) if (wait or "").replace(".", "", 1).isdigit() else 2 ** attempt)
                continue
            raise RuntimeError(last_error) from error
        except urllib.error.URLError as error:
            last_error = f"network: {error.reason}"
            if isinstance(error.reason, ConnectionRefusedError):   # nothing listens there (Ollama stopped)
                raise ModelUnavailable(last_error) from error
            if attempt < MAX_ATTEMPTS:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(last_error) from error
    raise RuntimeError(last_error or "no answer")


def chat(url: str, model: str, messages: list, *, schema: dict | None = None, tools: list | None = None,
         max_tokens: int = 4096, think: bool | None = None, timeout: float = 600) -> dict:
    """One chat-completions call. Returns the assistant message: {role, content, tool_calls?}.

    `model` first, then REASONER_FALLBACK_MODELS, skipping any found down in the last
    DOWN_SECONDS (unless every one of them is)."""
    global last_model
    thinking = thinking_enabled() if think is None else think
    body = {"model": model, "messages": with_schema(messages, schema), "temperature": 0, "seed": 0,
            "max_tokens": max_tokens, "stream": False,
            "chat_template_kwargs": {"enable_thinking": thinking}}
    if tools:
        body["tools"] = tools
    candidates = list(dict.fromkeys([(model, url), *fallback_models(url)]))
    now = time.monotonic()
    up = [c for c in candidates if now - _down.get(c, -DOWN_SECONDS) >= DOWN_SECONDS]
    errors = []
    for name, address in up or candidates:
        own = address == url
        call = {**body, "model": name}
        if not own and not thinking:
            call["reasoning_effort"] = "none"     # how Ollama's OpenAI endpoint switches thinking off
        try:
            reply = _post(address, call, timeout, with_key=own)
        except ModelUnavailable as error:
            _down[(name, address)] = time.monotonic()
            errors.append(f"{name}: {error}")
            log.warning("model %s is unavailable, trying the next one (%s)", name, error)
            continue
        _down.pop((name, address), None)
        if (name, address) != (model, url):
            log.warning("answered by fallback model %s%s (%s is unavailable)",
                        name, "" if own else f" at {address}", model)
        last_model = name
        break
    else:
        hint = "" if len(candidates) > 1 else " -- set REASONER_FALLBACK_MODELS in .env to use another model meanwhile"
        raise ModelUnavailable("no model available: " + " | ".join(errors) + hint)
    message = (reply.get("choices") or [{}])[0].get("message") or {}
    out = {"role": "assistant", "content": clean(message.get("content") or "")}
    if schema:
        out["content"] = first_json(out["content"])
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
