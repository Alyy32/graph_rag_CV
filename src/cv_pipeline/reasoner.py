"""Deduce which requirements a CV demonstrates, without letting the model invent.

Retrieval has been measured three times on this task and cannot close the gap.
A CV says "j'ai entraîné un modèle de prévision de la demande"; ESCO says
`data science`. There is no lexical overlap and no vector is going to find one,
because the step between them is an inference: building that implies knowing
this. That is what this module does, and it is the only part of the pipeline
where a generative model is used at all.

The design question is therefore not "how do we stop it hallucinating" but
"how do we make hallucination impossible to express". The answer is to take
away its vocabulary:

  * It never writes the name of a skill. The graph supplies the candidate
    requirements, numbered; the CV supplies the sentences, numbered; the model
    replies with pairs of integers and nothing else.
  * Every integer it returns is checked against the lists it was given. An index
    out of range, a duplicate, a malformed reply -- all dropped before anything
    reaches the caller.
  * Each accepted deduction carries the sentence it rests on, so a student reads
    the claim and the evidence together and can overrule both.

A model that can only emit indices into a graph-supplied list cannot name a
competence ESCO does not define, cannot attribute it to a sentence the CV does
not contain, and cannot inflate coverage with an invented requirement. What it
can still do is reason wrongly -- claim a sentence demonstrates something it
does not -- which is why `unsupported` and the measured acceptance rate are
reported rather than hidden.

Runs locally through Ollama by default: free, offline, and reproducible for a
defence demo. `generate` is the only thing a different backend has to replace.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

# Both overridable from the environment, so swapping the model -- or the whole
# backend -- is a config change and not an edit. The 7B default was measured as
# unfit for this task: see scripts/bench_deduction.py.
OLLAMA_URL = os.environ.get("REASONER_URL", "http://127.0.0.1:11434/api/chat")
MODEL = os.environ.get("REASONER_MODEL", "qwen2.5:7b-instruct")
TIMEOUT = 180
MAX_REQUIREMENTS = 40      # keep the prompt short enough to stay reliable
MAX_SENTENCES = 30

SYSTEM = """Tu analyses un CV pour un conseiller d'orientation.

On te donne des PHRASES numérotées extraites d'un CV, et des COMPÉTENCES
numérotées exigées par un métier.

Ta tâche : pour chaque compétence, décider si une phrase du CV démontre que le
candidat la possède déjà — y compris lorsque la phrase ne la nomme pas. Par
exemple « j'ai entraîné un modèle de prévision » démontre une compétence en
science des données sans employer ces mots.

Règles absolues :
- Réponds UNIQUEMENT par un tableau JSON, rien d'autre.
- Chaque élément : {"c": <numéro de compétence>, "p": <numéro de phrase>}
- N'invente aucun numéro. N'utilise que ceux fournis.
- Dans le doute, n'inclus pas la compétence. Une compétence déclarée à tort
  masque une vraie lacune, ce qui est l'erreur la plus grave ici.
- Si aucune compétence n'est démontrée, réponds []."""


@dataclass
class Deduction:
    """One accepted inference: this requirement, shown by this sentence."""
    uri: str
    label: str
    sentence: str

    def as_dict(self) -> dict:
        return {"uri": self.uri, "label": self.label, "sentence": self.sentence}


class Reasoner:
    """Constrained deduction over candidates the graph supplied."""

    def __init__(self, model: str = MODEL, url: str = OLLAMA_URL,
                 timeout: int = TIMEOUT):
        self.model = model
        self.url = url
        self.timeout = timeout
        self.last_raw = ""
        self.last_rejected = 0

    # ------------------------------------------------------------- the backend
    def available(self) -> bool:
        """Is a local model actually reachable? Checked without generating."""
        try:
            root = self.url.rsplit("/api/", 1)[0]
            with urllib.request.urlopen(f"{root}/api/tags", timeout=5) as response:
                tags = json.loads(response.read())
            names = {model.get("name", "") for model in tags.get("models", [])}
            return any(name.startswith(self.model.split(":")[0]) for name in names)
        except Exception:                        # noqa: BLE001 - absence is an answer
            return False

    def generate(self, system: str, user: str) -> str:
        """The only backend-specific call. Temperature 0, so a run reproduces."""
        payload = json.dumps({
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "stream": False,
            # A fixed seed as well as temperature 0. Ollama reseeds per request
            # otherwise, and the same prompt returned [] on one run and 20
            # claims on the next -- which would make every figure in the report
            # unreproducible.
            "options": {"temperature": 0, "seed": 0, "num_predict": 512},
        }).encode("utf-8")
        request = urllib.request.Request(
            self.url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read())
        return body.get("message", {}).get("content", "")

    # ----------------------------------------------------------------- parsing
    @staticmethod
    def parse(raw: str, n_requirements: int, n_sentences: int):
        """Read back pairs of indices, discarding anything that is not one.

        This is the gate. The model's reply is untrusted text: it may be prose,
        truncated JSON, or indices that do not exist. Only well-formed pairs
        inside both ranges survive, and the count of everything else is kept so
        the rate can be reported instead of assumed.
        """
        kept, rejected, seen = [], 0, set()
        block = re.search(r"\[.*]", raw, re.S)
        candidates = []
        if block:
            try:
                parsed = json.loads(block.group(0))
                if isinstance(parsed, list):
                    candidates = parsed
            except (ValueError, TypeError):
                candidates = []
        if not candidates:
            # a model that wrapped its answer in prose still gets read, but only
            # through the same integer-pair door
            candidates = [{"c": int(c), "p": int(p)} for c, p in
                          re.findall(r'"c"\s*:\s*(\d+)\s*,\s*"p"\s*:\s*(\d+)', raw)]

        for item in candidates:
            if not isinstance(item, dict):
                rejected += 1
                continue
            try:
                requirement = int(item["c"])
                sentence = int(item["p"])
            except (KeyError, TypeError, ValueError):
                rejected += 1
                continue
            if not (0 <= requirement < n_requirements and 0 <= sentence < n_sentences):
                rejected += 1          # an index the prompt never offered
                continue
            if requirement in seen:
                rejected += 1          # one claim per requirement
                continue
            seen.add(requirement)
            kept.append((requirement, sentence))
        return kept, rejected

    # --------------------------------------------------------------- deduction
    def deduce(self, requirements, sentences) -> list:
        """Which of these requirements do these sentences demonstrate?

        `requirements` are dicts with uri and label, as the graph returns them.
        Returns accepted Deductions; `last_rejected` holds how many of the
        model's claims were thrown away for not being valid indices.
        """
        requirements = list(requirements)[:MAX_REQUIREMENTS]
        sentences = list(sentences)[:MAX_SENTENCES]
        self.last_raw, self.last_rejected = "", 0
        if not requirements or not sentences:
            return []

        prompt = "PHRASES DU CV :\n" + "\n".join(
            f"{i}. {s}" for i, s in enumerate(sentences))
        prompt += "\n\nCOMPÉTENCES EXIGÉES :\n" + "\n".join(
            f"{i}. {r['label']}" for i, r in enumerate(requirements))
        prompt += "\n\nJSON :"

        try:
            self.last_raw = self.generate(SYSTEM, prompt)
        except Exception as problem:             # noqa: BLE001 - any backend
            # A failed call yields no claims, which is the safe direction: the
            # gap then reports the requirement as missing, never as held.
            print(f"reasoner unavailable ({type(problem).__name__}: {problem}); "
                  "deduction skipped")
            return []

        pairs, self.last_rejected = self.parse(
            self.last_raw, len(requirements), len(sentences))
        return [Deduction(uri=requirements[c]["uri"],
                          label=requirements[c]["label"],
                          sentence=sentences[p]) for c, p in pairs]


class AnthropicReasoner(Reasoner):
    """The same constrained deduction, run on Claude Haiku 5.5 through the API.

    Only `generate` and `available` differ from the local backend. The guard --
    `parse`, the index checks, one claim per requirement -- is inherited
    unchanged, so swapping the model cannot widen what it is allowed to say.

    Haiku 5.5 takes no `temperature`, `top_p` or `top_k` (the Messages API
    rejects them for this model), so this backend cannot be made bit-for-bit
    reproducible by a seed. Reproducibility is measured instead, by repeated
    identical runs in scripts/bench_deduction.py, and reported as a rate.
    """

    # USD per million tokens (input, output), claude-haiku-5-5 list price. Kept
    # here so the cost the benchmark prints is computed, not remembered.
    PRICE_PER_MTOK = (0.10, 0.50)

    def __init__(self, model: str = "claude-haiku-5-5", timeout: int = 120):
        super().__init__(model=model, url="anthropic", timeout=timeout)
        self._client = None
        self.last_usage = (0, 0)
        self.total_usage = [0, 0]

    def cost_usd(self) -> float:
        """What the calls made so far cost, from the tokens the API reported."""
        tokens_in, tokens_out = self.total_usage
        price_in, price_out = self.PRICE_PER_MTOK
        return (tokens_in * price_in + tokens_out * price_out) / 1_000_000

    @staticmethod
    def has_key() -> bool:
        """Is a key present? Checked without reading or printing its value."""
        return bool(os.environ.get("ANTHROPIC_API_KEY")
                    or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    def available(self) -> bool:
        return self.has_key()

    def _client_or_create(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(timeout=self.timeout, max_retries=2)
        return self._client

    def generate(self, system: str, user: str) -> str:
        message = self._client_or_create().messages.create(
            model=self.model,
            max_tokens=1024,
            # Haiku 5.5 thinks by default; for selecting integers from a short
            # list, low effort is the setting that matches the task. Measured,
            # not assumed -- see scripts/bench_deduction.py.
            output_config={"effort": "low"},
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        usage = getattr(message, "usage", None)
        self.last_usage = (getattr(usage, "input_tokens", 0),
                           getattr(usage, "output_tokens", 0))
        self.total_usage[0] += self.last_usage[0]
        self.total_usage[1] += self.last_usage[1]
        return "".join(block.text for block in message.content
                       if getattr(block, "type", "") == "text")
