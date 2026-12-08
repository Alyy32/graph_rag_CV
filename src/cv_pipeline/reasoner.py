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
import urllib.parse
import urllib.request
from dataclasses import dataclass

# Both overridable from the environment, so swapping the model -- or the whole
# backend -- is a config change and not an edit. qwen2.5:7b-instruct, the
# first default, was measured as unfit (it abstained, or claimed 20 skills
# from four sentences). qwen3.5:9b, judging one pair at a time, was measured
# as fit: 16 deductions, identical over 3 runs, 0 malformed replies, and it
# fits an 8 GB laptop GPU entirely at a 4k context.
OLLAMA_URL = os.environ.get("REASONER_URL", "http://127.0.0.1:11434/api/chat")
MODEL = os.environ.get("REASONER_MODEL", "qwen3.5:9b")
TIMEOUT = 180


def auth_headers() -> dict:
    """The access key of a model hosted elsewhere (REASONER_API_KEY), when there is one.

    A model on a rented or borrowed GPU is reachable from the internet, so it
    sits behind a key; Ollama on this PC needs none.
    """
    key = os.environ.get("REASONER_API_KEY", "")
    return {"Authorization": f"Bearer {key}"} if key else {}


def is_remote(url: str) -> bool:
    """True when the model is not on this machine."""
    host = urllib.parse.urlparse(url).hostname or ""
    return host not in ("127.0.0.1", "localhost", "::1", "")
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


# The framing the pipeline actually uses. Asking a 9B model to sweep a list of
# 15-40 competences in one reply failed both ways it can fail: with thinking off
# it answered [] instantly every time; with thinking on it reasoned well but ran
# out of context before writing the answer (done_reason=length after ~3,500
# tokens). One yes/no question per (sentence, requirement) pair -- the pairs
# chosen by the retriever -- is short enough to answer without thinking, and is
# how the closest published system frames matching too (CareerPathKG, EACL 2026,
# uses a binary f_match classifier per skill/requirement pair).
PAIR_SYSTEM = """Tu évalues si une phrase de CV démontre une compétence professionnelle.
Une phrase démontre une compétence si la personne a manifestement exercé cette
compétence pour faire ce qu'elle décrit, même sans la nommer.
Exemple : « J'ai corrigé les bugs signalés par les utilisateurs » démontre
« debug software ». « J'ai rédigé le guide utilisateur » ne démontre pas
« debug software ».
Réponds uniquement {"demontre": true} ou {"demontre": false}."""

# The same question for a numbered list of pairs, for a large hosted model (one
# call instead of one per pair). The model may only return pair numbers.
BATCH_SYSTEM = """Tu évalues si des phrases de CV démontrent des compétences professionnelles.
On te donne une liste numérotée de paires (phrase, compétence). Une phrase démontre
une compétence si la personne a manifestement exercé cette compétence pour faire ce
qu'elle décrit, même sans la nommer.
Exemple : « J'ai corrigé les bugs signalés par les utilisateurs » démontre
« debug software ». « J'ai rédigé le guide utilisateur » ne démontre pas
« debug software ».
Juge chaque paire séparément. Dans le doute, n'inclus pas la paire : une compétence
déclarée à tort masque une vraie lacune.
Réponds uniquement {"demontre": [numéros des paires démontrées]}, ou {"demontre": []}."""
BATCH_SCHEMA = {"type": "object",
                "properties": {"demontre": {"type": "array", "items": {"type": "integer"}}},
                "required": ["demontre"]}

# The whole of what the model may say about a pair: one boolean.
PAIR_SCHEMA = {"type": "object",
               "properties": {"demontre": {"type": "boolean"}},
               "required": ["demontre"], "additionalProperties": False}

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
        self.last_thinking = ""
        self.last_rejected = 0
        self.last_judged = 0
        # Set per call by `deduce`: the JSON schema of the only replies allowed.
        self._format = None
        # A small context keeps the model inside 8 GB of VRAM: the prompts here
        # stay under ~1,500 tokens, and it is the context window, not the
        # weights, that quietly pushes a 9B model out of VRAM into scarce RAM.
        self.num_ctx = int(os.environ.get("REASONER_NUM_CTX", "4096"))
        # Thinking models spend tokens reasoning before they answer, and those
        # count against num_predict; 512 would cut the answer off mid-thought.
        self.num_predict = int(os.environ.get("REASONER_NUM_PREDICT", "4096"))
        think = os.environ.get("REASONER_THINK")
        self.think = None if think is None else think not in ("0", "false", "no")

    # ------------------------------------------------------------- the backend
    def available(self) -> bool:
        """Is a local model actually reachable? Checked without generating."""
        from src.cv_pipeline import llm_http
        if llm_http.is_openai(self.url):
            return llm_http.available(self.url)
        try:
            root = self.url.rsplit("/api/", 1)[0]
            request = urllib.request.Request(f"{root}/api/tags", headers=auth_headers())
            with urllib.request.urlopen(request, timeout=8) as response:
                tags = json.loads(response.read())
            names = {model.get("name", "") for model in tags.get("models", [])}
            return any(name.startswith(self.model.split(":")[0]) for name in names)
        except Exception:                        # noqa: BLE001 - absence is an answer
            return False

    def generate(self, system: str, user: str) -> str:
        """The only backend-specific call. Temperature 0, so a run reproduces."""
        from src.cv_pipeline import llm_http
        if llm_http.is_openai(self.url):
            message = llm_http.chat(self.url, self.model,
                                    [{"role": "system", "content": system}, {"role": "user", "content": user}],
                                    schema=self._format, max_tokens=self.num_predict, think=self.think)
            self.last_thinking = ""
            return message["content"]
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "stream": False,
            # A fixed seed as well as temperature 0. Ollama reseeds per request
            # otherwise, and the same prompt returned [] on one run and 20
            # claims on the next -- which would make every figure in the report
            # unreproducible.
            "options": {"temperature": 0, "seed": 0,
                        "num_predict": self.num_predict, "num_ctx": self.num_ctx},
        }
        if self._format is not None:
            # Constrained decoding: the model cannot emit a token that would
            # break this schema, so malformed JSON and out-of-range indices are
            # prevented at generation time. `parse` still checks afterwards --
            # the schema is the first gate, not the only one.
            body["format"] = self._format
        if self.think is not None:
            body["think"] = self.think
        request = urllib.request.Request(
            self.url, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", **auth_headers()})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            reply = json.loads(response.read())
        message = reply.get("message", {})
        self.last_thinking = message.get("thinking", "") or ""
        return message.get("content", "")

    @staticmethod
    def schema(n_requirements: int, n_sentences: int) -> dict:
        """The only replies allowed: an array of {c, p} with c and p drawn from
        the indices actually offered. Enumerating them, rather than giving a
        range, is what makes an invented index unrepresentable."""
        return {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "c": {"type": "integer", "enum": list(range(n_requirements))},
                    "p": {"type": "integer", "enum": list(range(n_sentences))},
                },
                "required": ["c", "p"],
                "additionalProperties": False,
            },
        }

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

        use_schema = os.environ.get("REASONER_SCHEMA", "1") not in ("0", "false", "no")
        self._format = (self.schema(len(requirements), len(sentences))
                        if use_schema else None)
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


    # ----------------------------------------------------------- pair judging
    @staticmethod
    def read_verdict(raw: str):
        """True, False, or None when the reply is not the one allowed shape."""
        block = re.search(r"\{.*\}", raw or "", re.S)
        if not block:
            return None
        try:
            value = json.loads(block.group(0)).get("demontre")
        except (ValueError, TypeError, AttributeError):
            return None
        return value if isinstance(value, bool) else None

    def judge(self, sentence: str, label: str):
        """Does this sentence demonstrate this competence? True / False / None."""
        self._format = PAIR_SCHEMA
        previous_think = self.think
        if self.think is None:
            # short questions need no chain of thought, and with it on a
            # thinking model spends minutes on what is a yes/no
            self.think = False
        try:
            raw = self.generate(PAIR_SYSTEM,
                                f"Phrase : {sentence}\nCompétence : {label}")
        finally:
            self.think = previous_think
        return self.read_verdict(raw)

    def deduce_batch(self, pairs, chunk: int = 60):
        """All the pairs in one question per chunk: a large hosted model handles a
        numbered list, and one call instead of forty is what makes deduction take
        seconds rather than minutes on a rate-limited endpoint.

        Same guard as the pair-by-pair path: the model may only return numbers of
        pairs it was given; any other number is dropped and counted as rejected.
        Returns the accepted Deductions, or None when a reply cannot be read --
        the caller then asks pair by pair, so nothing is lost silently.
        """
        verdicts, rejected = {}, 0
        for start in range(0, len(pairs), chunk):
            part = pairs[start:start + chunk]
            user = "\n".join(f"{i}. Phrase : {sentence}\n   Compétence : {requirement['label']}"
                             for i, (requirement, sentence) in enumerate(part, 1))
            previous = (self._format, self.think)
            self._format, self.think = BATCH_SCHEMA, False
            try:
                raw = self.generate(BATCH_SYSTEM, user)
            except Exception:                    # noqa: BLE001 - fall back to pair by pair
                return None
            finally:
                self._format, self.think = previous
            block = re.search(r"\{.*\}", raw or "", re.S)
            try:
                chosen = json.loads(block.group(0)).get("demontre") if block else None
            except (ValueError, AttributeError):
                chosen = None
            if not isinstance(chosen, list):
                return None
            for number in chosen:
                if isinstance(number, int) and 1 <= number <= len(part):
                    verdicts[start + number - 1] = True
                else:
                    rejected += 1                # a number that was never offered
        accepted, held = [], set()
        for index, (requirement, sentence) in enumerate(pairs):
            if verdicts.get(index) and requirement["uri"] not in held:
                held.add(requirement["uri"])
                accepted.append(Deduction(uri=requirement["uri"], label=requirement["label"],
                                          sentence=sentence))
        self.last_judged, self.last_rejected = len(pairs), rejected
        return accepted

    def deduce_pairs(self, pairs) -> list:
        """Judge (requirement, sentence) pairs the retriever proposed.

        Returns a Deduction for each pair judged true, one per requirement.
        A failed call or a malformed reply counts as "no": the requirement then
        stays missing, which is the safe direction.
        """
        from src.cv_pipeline import llm_http
        if (llm_http.is_openai(self.url) and len(pairs) > 1
                and os.environ.get("REASONER_BATCH", "1") not in ("0", "false", "no")):
            batched = self.deduce_batch(pairs)
            if batched is not None:
                return batched
        self.last_raw, self.last_rejected, self.last_judged = "", 0, 0
        accepted, held = [], set()
        for requirement, sentence in pairs:
            if requirement["uri"] in held:
                continue
            try:
                verdict = self.judge(sentence, requirement["label"])
            except Exception as problem:         # noqa: BLE001 - any backend
                print(f"reasoner unavailable ({type(problem).__name__}: {problem}); "
                      "deduction stopped")
                break
            self.last_judged += 1
            if verdict is None:
                self.last_rejected += 1          # not the one allowed shape
            elif verdict:
                held.add(requirement["uri"])
                accepted.append(Deduction(uri=requirement["uri"],
                                          label=requirement["label"],
                                          sentence=sentence))
        return accepted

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
