"""Can a local model drive the pipeline as an agent, without inventing?

The deduction benchmark asks the model one constrained question at a time. An
agent is harder: it has to decide WHICH tool to call, WITH WHAT arguments, WHEN
to stop, and then answer in prose -- and prose is where invention hides. This
runs src/cv_pipeline/agent.py on the benchmark CVs and records, per scenario:

    whether it called skill_gap, and whether the job it passed resolved to the
    right ESCO occupation; how many steps and seconds it took; and how many
    ESCO skills its answer names that NO tool returned -- inventions.

skill_gap runs deduction on the same model, so the agent can report skills the
CV demonstrates without naming, each with the sentence it rests on.

    AGENT_MODEL=qwen3.5:9b python scripts/bench_agent_tools.py
    AGENT_DEDUCTION=0 ...   to measure the agent without deduction
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "report" / "metrics" / "agent_tools_bench.json"

SCENARIOS = [
    ("étudiante ILIA (data)", "data scientist",
     "Quelles compétences me manquent pour devenir data scientist ?"),
    ("dev fullstack", "software developer",
     "Est-ce que je suis prêt pour un poste de software developer ?"),
    ("infirmière", "nurse responsible for general care",
     "Qu'est-ce que je dois encore apprendre pour être infirmière en soins généraux ?"),
]


def main() -> int:
    spec = importlib.util.spec_from_file_location("bd", ROOT / "scripts" / "bench_deduction.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)

    from src.cv_pipeline.agent import MODEL, NUM_CTX, CareerAgent
    from src.cv_pipeline.graph import EscoGraph
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.reasoner import Reasoner
    from src.cv_pipeline.skills import SkillExtractor

    deduction = os.environ.get("AGENT_DEDUCTION", "1") not in ("0", "false", "no")
    graph = EscoGraph()
    matcher = OccupationMatcher(use_reranker=False)
    reasoner = Reasoner(model=MODEL) if deduction else None
    extractor = SkillExtractor(encoder=matcher.retriever, reasoner=reasoner)
    agent = CareerAgent(extractor, graph, matcher)
    print(f"model: {MODEL}   graph: {graph.backend}   context: {NUM_CTX}"
          f"   deduction: {'on' if deduction else 'off'}\n")

    results = {}
    for name, expected_job, question in SCENARIOS:
        run = agent.run(bench.CVS[name][0], question)
        right_job = (run.resolved_job or "").lower() == expected_job.lower()
        deduced_labels = {d["label"].lower() for d in run.deduced}
        mentions_deduced = [label for label in run.grounded if label in deduced_labels]

        print(f"=== {name}")
        print(f"    outils appelés  : {[c['tool'] + (' ' + json.dumps(c['args'], ensure_ascii=False) if c['args'] else '') for c in run.calls]}")
        print(f"    métier résolu   : {run.resolved_job}  "
              f"({'correct' if right_job else 'FAUX' if run.resolved_job else 'jamais appelé'})")
        print(f"    étapes          : {run.steps}   ({run.seconds:.0f}s)")
        print(f"    compétences citées et fournies par un outil : {len(run.grounded)}")
        print(f"      dont déduites de l'expérience            : {len(mentions_deduced)}"
              f" (sur {len(run.deduced)} renvoyées par skill_gap)")
        print(f"    compétences citées SANS source (inventées)  : {len(run.invented)} {run.invented[:5]}")
        print(f"    réponse : {run.answer.strip()[:420]}")
        print()
        results[name] = {
            "tool_calls": run.calls, "resolved_job": run.resolved_job,
            "right_job": right_job, "steps": run.steps,
            "seconds": round(run.seconds, 1), "grounded_skills": run.grounded,
            "deduced_mentioned": mentions_deduced,
            "invented_skills": run.invented, "answer": run.answer.strip(),
        }

    print("=" * 58)
    print(f"skill_gap appelé       : {sum(any(c['tool'] == 'skill_gap' for c in r['tool_calls']) for r in results.values())}/{len(results)}")
    print(f"bon métier résolu      : {sum(r['right_job'] for r in results.values())}/{len(results)}")
    print(f"compétences sourcées   : {sum(len(r['grounded_skills']) for r in results.values())}")
    print(f"  dont déduites        : {sum(len(r['deduced_mentioned']) for r in results.values())}")
    print(f"compétences inventées  : {sum(len(r['invented_skills']) for r in results.values())}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"model": MODEL, "graph": graph.backend,
                               "num_ctx": NUM_CTX, "deduction": deduction,
                               "scenarios": results},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwritten: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
