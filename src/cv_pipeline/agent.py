"""A career-guidance agent that may only talk about what the pipeline returned.

The model decides which tool to call and writes the answer; everything it says
about the student's skills must come out of a tool. Three tools:

    read_cv              the ESCO skills the extractor found in the CV
    skill_gap(job)       covered / plausible / deduced / missing for a target job,
                         from Neo4j, with deduction run on the same local model
    find_companies(job)  companies of the job's sectors already in the graph,
                         with the address each publishes and the graph path

The model's prose is the one place invention could still hide, so every run is
checked afterwards: each ESCO skill named in the answer is matched against the
labels the tools actually returned, and each email or URL against the contacts
find_companies returned; anything else is reported as invented. On qwen3.5:9b
that count was 0 of 65 skills on the benchmark CVs, and 0 contacts.

There is deliberately no job-offer search: no offer source is reachable
(LinkedIn and Indeed forbid scraping), and a tool with nothing behind it would
invite exactly the invention this design exists to prevent.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from src.cv_pipeline.reasoner import auth_headers

URL = os.environ.get("REASONER_URL", "http://127.0.0.1:11434/api/chat")
MODEL = os.environ.get("AGENT_MODEL", os.environ.get("REASONER_MODEL", "qwen3.5:9b"))
# The agent's conversation carries the CV and tool results, so it needs more
# room than a single yes/no question. At 8192 qwen3.5:9b runs 12% on the CPU
# on an 8 GB card; measured as acceptable (70 C, nothing failed).
NUM_CTX = int(os.environ.get("AGENT_NUM_CTX", "8192"))
MAX_STEPS = 4
MAX_MISSING = 25          # keep tool output, and so the context, bounded

SYSTEM = """Tu es un conseiller d'orientation pour des étudiants.
Tu disposes d'outils qui lisent le CV de l'étudiant et comparent ses compétences
à un métier, à partir du référentiel ESCO.
Règles :
- Utilise les outils pour toute affirmation sur les compétences de l'étudiant.
- Cite les compétences EXACTEMENT comme les outils les renvoient (en français), sans les traduire.
- Ne mentionne aucune compétence qu'un outil n'a pas renvoyée.
- Une compétence « deduced » est déduite d'une phrase du CV : présente-la comme
  probable et cite la phrase, pour que l'étudiant puisse la confirmer.
- Pour les entreprises, n'utilise que celles renvoyées par find_companies. Pour
  chacune, donne tout ce que l'outil renvoie, exactement : nom, ville, adresse
  postale (address), taille (headcount), e-mail (email), site (website), SIREN,
  puis pourquoi elle est proposée (why). L'e-mail est ce dont l'étudiant a
  besoin pour postuler ; ne le remplace jamais par la ville.
- Réponds en français, brièvement."""

TOOLS = [
    {"type": "function", "function": {
        "name": "read_cv",
        "description": "Renvoie les compétences ESCO trouvées dans le CV de l'étudiant.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "find_companies",
        "description": ("Renvoie des entreprises du secteur du métier visé, déjà dans le "
                        "graphe, avec l'adresse qu'elles publient pour une candidature "
                        "spontanée et le chemin qui les relie au profil."),
        "parameters": {"type": "object",
                       "properties": {
                           "target_job": {"type": "string",
                                          "description": "Intitulé du métier visé, en anglais"},
                           "departement": {"type": "string",
                                           "description": "Numéro de département, ex. 21"}},
                       "required": ["target_job"]}}},
    {"type": "function", "function": {
        "name": "skill_gap",
        "description": ("Compare le CV à un métier visé. Renvoie les compétences "
                        "couvertes, plausibles, déduites de l'expérience, et "
                        "manquantes pour ce métier."),
        "parameters": {"type": "object",
                       "properties": {"target_job": {
                           "type": "string",
                           "description": "Intitulé du métier visé, en anglais"}},
                       "required": ["target_job"]}}},
]


def _title(match) -> str:
    """The job's French ESCO title when there is one."""
    return getattr(match, "title_fr", "") or match.title


def longest_matches(labels):
    """Drop labels found only as part of a longer label also found.

    ESCO has both `manage data` and `manage data collection systems`; an answer
    quoting the second contains the first as a substring, which a naive check
    counts as an invention.
    """
    return {label for label in labels
            if not any(label != other and label in other for other in labels)}


@dataclass
class AgentRun:
    answer: str = ""
    calls: list = field(default_factory=list)
    resolved_job: str | None = None
    steps: int = 0
    seconds: float = 0.0
    returned: set = field(default_factory=set)   # lowercased labels tools returned
    deduced: list = field(default_factory=list)  # skill_gap's deduced entries
    companies: list = field(default_factory=list)          # find_companies' rows
    contacts: set = field(default_factory=set)             # emails / sites returned
    invented_contacts: list = field(default_factory=list)  # in the answer, not returned
    grounded: list = field(default_factory=list)
    invented: list = field(default_factory=list)


class CareerAgent:
    """Tool loop over the existing pipeline, with a grounding check at the end."""

    def __init__(self, extractor, graph, matcher, model: str = MODEL,
                 url: str = URL, num_ctx: int = NUM_CTX, chat=None, recommender=None):
        self.extractor = extractor
        self.graph = graph
        self.matcher = matcher
        self.recommender = recommender
        self.model = model
        self.url = url
        self.num_ctx = num_ctx
        self._chat = chat or self._ollama_chat
        # Deduction and conversation share one model. Ollama reloads a model
        # whenever num_ctx changes, so they must ask for the same context or
        # every tool call would cost a ~40 s reload.
        reasoner = getattr(extractor, "reasoner", None)
        if reasoner is not None and hasattr(reasoner, "num_ctx"):
            reasoner.num_ctx = num_ctx
        # ESCO skill names the check below looks for in an answer: every English one, and the French
        # competences ("gérer des systèmes de…"). French knowledge items are subjects ("base de données",
        # "services web") that advice mentions in passing without saying the student has them.
        names = list(extractor.labels_en) + [info.get("label_fr", "") for info in getattr(extractor, "info", {}).values()
                                             if info.get("type") != "knowledge"]
        self.catalogue = {label.lower() for label in names if len(label.split()) >= 2}

    # ---------------------------------------------------------------- backend
    def _ollama_chat(self, messages):
        from src.cv_pipeline import llm_http
        if llm_http.is_openai(self.url):
            # the API wants ids on tool calls and results, and refuses Ollama's `tool_name`
            wanted = ("role", "content", "tool_calls", "tool_call_id")
            clean = [{k: m[k] for k in wanted if k in m} for m in messages]
            return llm_http.chat(self.url, self.model, clean, tools=TOOLS, max_tokens=4096, timeout=600)
        body = {"model": self.model, "messages": messages, "tools": TOOLS,
                "stream": False,
                "options": {"temperature": 0, "seed": 0, "num_ctx": self.num_ctx,
                            "num_predict": 4096}}
        request = urllib.request.Request(
            self.url, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", **auth_headers()})
        try:
            with urllib.request.urlopen(request, timeout=600) as response:
                return json.loads(response.read())["message"]
        except urllib.error.HTTPError as error:
            # Ollama explains a 500 in the body; without it the student sees
            # only "Internal Server Error" and nobody can tell why.
            detail = error.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"Ollama {error.code}: {detail}") from error

    # ------------------------------------------------------------------ tools
    @staticmethod
    def _remember(run, item):
        """A skill a tool returned counts as returned in both languages."""
        for key in ("label", "label_fr"):
            if item.get(key):
                run.returned.add(item[key].lower())

    def _read_cv(self, found, run):
        skills = [{"label": s.label, "label_fr": getattr(s, "label_fr", "")} for s in found.skills]
        for item in skills:
            self._remember(run, item)
        run.returned.update(t.name.lower() for t in found.technologies)
        return {"skills": [x["label_fr"] or x["label"] for x in skills] + [t.name for t in found.technologies]}

    def _skill_gap(self, found, run, target_job):
        job = str(target_job or "").strip()
        if not job:
            return {"error": "target_job manquant"}
        top = self.matcher.match([job], top_n=1)[0].matches[0]
        run.resolved_job = _title(top)
        gap = self.extractor.gap_against(self.graph, top.uri, found,
                                         reason=self.extractor.reasoner is not None)
        def fr(item):
            return item.get("label_fr") or item["label"]
        payload = {
            "matched_job": _title(top),
            "covered": [fr(c) for c in gap["covered"]],
            "plausible": [fr(p) for p in gap["plausible"]],
            "deduced": [{"label": fr(d), "because": d["because"][0]}
                        for d in gap.get("deduced", [])],
            "missing": [fr(m) for m in gap["missing"]][:MAX_MISSING],
        }
        for key in ("covered", "plausible", "deduced"):
            for item in gap.get(key, []):
                self._remember(run, item)
        for item in gap["missing"][:MAX_MISSING]:
            self._remember(run, item)
        run.deduced = payload["deduced"]
        return payload

    @staticmethod
    def _office_now(company: dict) -> tuple[str, str]:
        """(address, city) from the SIRENE base, which is kept up to date, as the
        Entreprises page shows them. The graph's own copy, written the day the company
        was found, is used when the base has no office in that departement."""
        from src.cv_pipeline.companies import departement_of
        from src.cv_pipeline.company_base import default_base
        stored = company.get("address") or "", company.get("city") or ""
        try:
            firm = default_base().by_siren(str(company.get("siren") or "")) or {}
        except Exception:                            # noqa: BLE001 - no base on this machine
            return stored
        offices = [o for o in firm.get("matching_etablissements") or []
                   if o["adresse"] and departement_of(o["code_postal"]) == company.get("departement")]
        if not offices or any(o["adresse"].casefold() == stored[0].casefold() for o in offices):
            return stored
        office = next((o for o in offices if o["libelle_commune"].casefold() == stored[1].casefold()), offices[0])
        return office["adresse"], office["libelle_commune"]

    def _find_companies(self, found, run, target_job, departement=None):
        """Companies already in the graph; reading only, so it answers in a second.

        Collecting new companies takes minutes and belongs to the Entreprises
        tab; the agent works on what the graph holds and says so when empty.
        """
        if self.recommender is None:
            return {"error": "recherche d'entreprises indisponible"}
        job = str(target_job or "").strip()
        if not job:
            return {"error": "target_job manquant"}
        top = self.matcher.match([job], top_n=1)[0].matches[0]
        run.resolved_job = run.resolved_job or _title(top)
        occupations = self.recommender.occupations(found.uris, {"uri": top.uri, "title": top.title})
        query = [{"uri": o["uri"], "weight": o["weight"], "shared_skills": o["shared_skills"]}
                 for o in occupations]
        dep = str(departement or "").strip().upper() or None
        rows = self.graph.recommend_companies(query, limit=10, departement=dep)
        from src.cv_pipeline.companies import display_name
        companies = []
        for row in rows:
            company, path = row["company"], row["path"]
            address, city = self._office_now(company)
            companies.append({
                "name": display_name(company.get("name") or ""), "city": city,
                "address": address,
                "headcount": company.get("headcount") or "",
                "website": company.get("website"), "email": company.get("email"),
                "email_kind": company.get("email_kind"),
                "email_published_on": company.get("source_page"),
                "siren": company.get("siren"),
                "siren_verified_on_site": bool(company.get("siren_on_site")),
                "why": (f"{path.get('occupation')} -> secteur {path.get('sector')} "
                        f"« {path.get('sector_label')} » -> NAF {path.get('naf')}")})
            run.contacts.update(v.lower() for v in (company.get("source_page"),) if v)
            run.contacts.update(v.lower() for v in (company.get("email"), company.get("website")) if v)
        run.companies = companies
        if not companies:
            return {"matched_job": top.title, "companies": [],
                    "note": "aucune entreprise dans le graphe pour ce secteur ; "
                            "l'onglet Entreprises peut en collecter"}
        return {"matched_job": top.title, "companies": companies}

    def call_tool(self, name, args, found, run):
        if name == "read_cv":
            return self._read_cv(found, run)
        if name == "skill_gap":
            return self._skill_gap(found, run, (args or {}).get("target_job", ""))
        if name == "find_companies":
            return self._find_companies(found, run, (args or {}).get("target_job", ""),
                                        (args or {}).get("departement"))
        return {"error": f"outil inconnu: {name}"}

    # ------------------------------------------------------------------- loop
    def run(self, cv_text: str, question: str) -> AgentRun:
        found = self.extractor.extract(cv_text)
        run = AgentRun()
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"Mon CV :\n{cv_text}\n\n{question}"}]
        started = time.time()
        for step in range(1, MAX_STEPS + 1):
            run.steps = step
            message = self._chat(messages)
            messages.append(message)
            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                run.answer = message.get("content", "") or ""
                break
            for call in tool_calls:
                function = call.get("function", {})
                name, args = function.get("name", ""), function.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                run.calls.append({"tool": name, "args": args})
                result = self.call_tool(name, args, found, run)
                reply = {"role": "tool", "tool_name": name, "content": json.dumps(result, ensure_ascii=False)}
                if call.get("id"):
                    reply["tool_call_id"] = call["id"]
                messages.append(reply)
        run.seconds = time.time() - started
        self.check_grounding(run)
        return run

    def check_grounding(self, run: AgentRun) -> AgentRun:
        """Which ESCO skills the answer names, and whether a tool returned each."""
        lowered = run.answer.lower()
        named = longest_matches({label for label in self.catalogue if label in lowered})
        run.grounded = sorted(named & run.returned)
        run.invented = sorted(named - run.returned)
        # The same rule for contacts: an address or site the answer gives must
        # be one a tool returned. A made-up recruitment address is worse than a
        # made-up skill -- a student would send a real application to it.
        emails = set(re.findall(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", lowered))
        sites = {u.rstrip(".,;)") for u in re.findall(r"https?://[^\s)\]>\"']+", lowered)}
        returned = {c.rstrip("/") for c in run.contacts}
        run.invented_contacts = sorted(c for c in emails | sites
                                       if c.rstrip("/") not in returned)
        return run
