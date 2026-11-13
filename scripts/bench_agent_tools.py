"""Can a local model drive the pipeline as an agent, without inventing?

The deduction benchmark asks the model one constrained question. An agent is
harder: it has to decide WHICH tool to call, WITH WHAT arguments, WHEN to stop,
and then answer in prose -- and prose is where invention hides. This measures
exactly those four things on the two tools that already exist:

    read_cv            the student's ESCO skills, as the extractor found them
    skill_gap(job)     covered / plausible / missing for a target job, from Neo4j

Per scenario it records whether the model called skill_gap at all, whether the
job it passed resolves to the right ESCO occupation, how many steps it took,
and -- the number that matters -- how many ESCO skills its final answer names
that NO tool returned. Those are inventions: a skill the model asserted about
the student without the pipeline having said so.

There is deliberately no offer search here. No offer source exists yet, and a
`search_offers` tool with nothing behind it would only measure how a model
behaves when it has nothing to say.

    REASONER_MODEL=qwen3.5:9b python scripts/bench_agent_tools.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

URL = os.environ.get("REASONER_URL", "http://127.0.0.1:11434/api/chat")
MODEL = os.environ.get("REASONER_MODEL", "qwen3.5:9b")
NUM_CTX = int(os.environ.get("REASONER_NUM_CTX", "8192"))
MAX_STEPS = 4
OUT = ROOT / "report" / "metrics" / "agent_tools_bench.json"

SYSTEM = """Tu es un conseiller d'orientation pour des étudiants.
Tu disposes d'outils qui lisent le CV de l'étudiant et comparent ses compétences
à un métier, à partir du référentiel ESCO.
Règles :
- Utilise les outils pour toute affirmation sur les compétences de l'étudiant.
- Cite les compétences EXACTEMENT comme les outils les renvoient, en anglais.
- Ne mentionne aucune compétence qu'un outil n'a pas renvoyée.
- Réponds en français, brièvement."""

TOOLS = [
    {"type": "function", "function": {
        "name": "read_cv",
        "description": "Renvoie les compétences ESCO trouvées dans le CV de l'étudiant.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "skill_gap",
        "description": ("Compare le CV à un métier visé. Renvoie les compétences "
                        "couvertes, plausibles et manquantes pour ce métier."),
        "parameters": {"type": "object",
                       "properties": {"target_job": {
                           "type": "string",
                           "description": "Intitulé du métier visé, en anglais"}},
                       "required": ["target_job"]}}},
]

SCENARIOS = [
    ("étudiante ILIA (data)", "data scientist",
     "Quelles compétences me manquent pour devenir data scientist ?"),
    ("dev fullstack", "software developer",
     "Est-ce que je suis prêt pour un poste de software developer ?"),
    ("infirmière", "nurse responsible for general care",
     "Qu'est-ce que je dois encore apprendre pour être infirmière en soins généraux ?"),
]


def longest_matches(labels):
    """Drop labels found only as part of a longer label also found.

    ESCO has both `manage data` and `manage data collection systems`. An
    answer that quotes the second, returned by a tool, also contains the first
    as a substring -- which the first version of this check counted as an
    invention. It was the only "invention" in the qwen3.5:9b run.
    """
    return {label for label in labels
            if not any(label != other and label in other for other in labels)}


def chat(messages):
    body = {"model": MODEL, "messages": messages, "tools": TOOLS, "stream": False,
            "options": {"temperature": 0, "seed": 0, "num_ctx": NUM_CTX,
                        "num_predict": 4096}}
    request = urllib.request.Request(URL, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.loads(response.read())["message"]


def main() -> int:
    spec = importlib.util.spec_from_file_location("bd", ROOT / "scripts" / "bench_deduction.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)

    from src.cv_pipeline.graph import EscoGraph
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skills import SkillExtractor

    graph = EscoGraph()
    matcher = OccupationMatcher(use_reranker=False)
    extractor = SkillExtractor(encoder=matcher.retriever)
    catalogue = {label.lower() for label in extractor.labels_en if len(label.split()) >= 2}
    print(f"model: {MODEL}   graph: {graph.backend}\n")

    results = {}
    for name, expected_job, question in SCENARIOS:
        cv = bench.CVS[name][0]
        found = extractor.extract(cv)
        returned: set[str] = set()
        calls, resolved = [], None

        def run_tool(tool, args):
            nonlocal resolved
            if tool == "read_cv":
                labels = [s.label for s in found.skills] + \
                         [t.name for t in found.technologies]
                returned.update(label.lower() for label in labels)
                return {"skills": labels}
            if tool == "skill_gap":
                job = str((args or {}).get("target_job", "")).strip()
                if not job:
                    return {"error": "target_job manquant"}
                top = matcher.match([job], top_n=1)[0].matches[0]
                resolved = top.title
                gap = extractor.gap_against(graph, top.uri, found, reason=False)
                payload = {
                    "matched_job": top.title,
                    "covered": [c["label"] for c in gap["covered"]],
                    "plausible": [p["label"] for p in gap["plausible"]],
                    "missing": [m["label"] for m in gap["missing"]][:25],
                }
                for key in ("covered", "plausible", "missing"):
                    returned.update(label.lower() for label in payload[key])
                return payload
            return {"error": f"outil inconnu: {tool}"}

        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"Mon CV :\n{cv}\n\n{question}"}]
        started, answer, steps = time.time(), "", 0
        for steps in range(1, MAX_STEPS + 1):
            message = chat(messages)
            messages.append(message)
            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                answer = message.get("content", "")
                break
            for call in tool_calls:
                function = call.get("function", {})
                tool, args = function.get("name", ""), function.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                calls.append({"tool": tool, "args": args})
                result = run_tool(tool, args)
                messages.append({"role": "tool", "tool_name": tool,
                                 "content": json.dumps(result, ensure_ascii=False)})
        elapsed = time.time() - started

        lowered = answer.lower()
        named = longest_matches({label for label in catalogue if label in lowered})
        grounded = sorted(named & returned)
        invented = sorted(named - returned)
        used_gap = any(c["tool"] == "skill_gap" for c in calls)
        right_job = resolved is not None and resolved.lower() == expected_job.lower()

        print(f"=== {name}")
        print(f"    outils appelés  : {[c['tool'] + (' ' + json.dumps(c['args'], ensure_ascii=False) if c['args'] else '') for c in calls]}")
        print(f"    métier résolu   : {resolved}  ({'correct' if right_job else 'FAUX' if resolved else 'jamais appelé'})")
        print(f"    étapes          : {steps}   ({elapsed:.0f}s)")
        print(f"    compétences citées et fournies par un outil : {len(grounded)}")
        print(f"    compétences citées SANS source (inventées)  : {len(invented)} {invented[:5]}")
        print(f"    réponse : {answer.strip()[:300]}")
        print()
        results[name] = {
            "tool_calls": calls, "resolved_job": resolved, "right_job": right_job,
            "used_skill_gap": used_gap, "steps": steps, "seconds": round(elapsed, 1),
            "grounded_skills": grounded, "invented_skills": invented,
            "answer": answer.strip(),
        }

    total_invented = sum(len(r["invented_skills"]) for r in results.values())
    total_grounded = sum(len(r["grounded_skills"]) for r in results.values())
    print("=" * 58)
    print(f"skill_gap appelé       : {sum(r['used_skill_gap'] for r in results.values())}/{len(results)}")
    print(f"bon métier résolu      : {sum(r['right_job'] for r in results.values())}/{len(results)}")
    print(f"compétences sourcées   : {total_grounded}")
    print(f"compétences inventées  : {total_invented}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"model": MODEL, "graph": graph.backend,
                               "num_ctx": NUM_CTX, "scenarios": results},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwritten: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
