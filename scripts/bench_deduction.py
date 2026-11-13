"""Does the deduction stage close the gap, and does the guard hold?

Retrieval was measured three times on this task and could not get a student CV
above ~13% coverage, because the step from "j'ai entraîné un modèle de
prévision" to `data science` is an inference. This measures the stage that does
make it, and - more importantly - measures how often the model tries to say
something it was not allowed to say.

Two numbers matter and they pull in opposite directions:

    coverage        how much of the job's core the CV is now credited with
    rejected        claims thrown away for not being valid indices into the
                    lists the prompt supplied

A rejected claim is the guard working, not the model failing: it is an attempt
to name a requirement or a sentence that does not exist, caught before it could
reach a student. Reporting it is the point. A system that cannot say how often
its model went out of bounds is asserting its own safety.

    python scripts/bench_deduction.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "report" / "metrics" / "deduction_bench.json"

CVS = {
    "étudiante ILIA (data)": ("""MARIE DUBOIS
Élève-ingénieure 5e année - Informatique & Intelligence Artificielle
COMPÉTENCES
Langages : Python, Java, SQL, C
Data & IA : pandas, scikit-learn, PyTorch, TensorFlow
EXPÉRIENCE
Stage développeuse data - Groupe Seb, Dijon, juin 2025 - août 2025
J'ai construit un pipeline de nettoyage de données pour les ventes de 12 pays
J'ai entraîné un modèle de prévision de la demande et mesuré son erreur chaque semaine
J'ai présenté les résultats aux équipes métier tous les mois
Projet académique - Détection d'anomalies industrielles, 2025
Nous avons annoté un jeu de 8000 images et entraîné un réseau de neurones convolutif
J'ai rédigé la documentation technique et préparé la soutenance
""", "data scientist"),
    "dev fullstack": ("""ALI BEN NAJJAR
Développeur Fullstack
COMPÉTENCES TECHNIQUES
Frontend : Angular, TypeScript ; Backend : Java, Python, Spring Boot, Flask
Bases de données : MySQL, PostgreSQL ; DevOps : Git, Docker, Jenkins, Linux
EXPÉRIENCE PROFESSIONNELLE
Développeur Fullstack Stagiaire, juil. 2026 - août 2026
Création d'un tableau de bord Angular permettant aux clients de suivre leurs commandes
Je conçois et je teste les interfaces de programmation applicatives REST du portail
Je corrige les anomalies remontées par les utilisateurs et je documente chaque correctif
""", "software developer"),
    "infirmière": ("""SONIA MARZOUKI
Infirmière Diplômée d'État
COMPÉTENCES
Soins infirmiers, Hygiène hospitalière, Pansements, Perfusions
EXPÉRIENCE PROFESSIONNELLE
Infirmière en chirurgie viscérale, janv. 2024 - mars 2026
J'assure la surveillance post-opératoire des patients ayant subi une chirurgie lourde
Je prépare et j'administre les traitements médicamenteux prescrits par le médecin
Je réalise les prélèvements sanguins et j'interprète les résultats urgents
Je participe à la désinfection du matériel chirurgical avant chaque intervention
""", "nurse responsible for general care"),
}


def main() -> int:
    from src.cv_pipeline.graph import EscoGraph
    from src.cv_pipeline.match import OccupationMatcher
    import os
    from src.cv_pipeline.reasoner import AnthropicReasoner, Reasoner
    from src.cv_pipeline.skills import SkillExtractor

    # REASONER_BACKEND=anthropic runs Claude Haiku 5.5; the default stays the
    # local model so the comparison in the report is run, not assumed.
    if os.environ.get("REASONER_BACKEND", "ollama") == "anthropic":
        reasoner = AnthropicReasoner()
    else:
        reasoner = Reasoner()
    if not reasoner.available():
        print(f"no backend available ({reasoner.model}): for anthropic, set "
              "ANTHROPIC_API_KEY; for ollama, start it")
        return 1
    repeats = int(os.environ.get("BENCH_REPEATS", "3"))

    graph = EscoGraph()
    matcher = OccupationMatcher(use_reranker=False)
    extractor = SkillExtractor(encoder=matcher.retriever, reasoner=reasoner)
    print(f"graph: {graph.backend}   model: {reasoner.model}\n")

    results, totals = {}, {"claims": 0, "rejected": 0, "deduced": 0}
    for name, (cv, target) in CVS.items():
        found = extractor.extract(cv)
        uri = matcher.match([target], top_n=1)[0].matches[0].uri

        before = extractor.gap_against(graph, uri, found, reason=False)
        # Run the same request several times. Without a seed, a non-zero
        # temperature or a model that samples, a single run proves nothing:
        # the figure reported is the set of claims that appeared in EVERY run.
        runs = []
        for _ in range(repeats):
            started = time.time()
            runs.append(extractor.gap_against(graph, uri, found, reason=True))
            runs[-1]["_seconds"] = time.time() - started
        after = runs[-1]
        elapsed = sum(r["_seconds"] for r in runs) / len(runs)
        stable = set.intersection(*[{d["uri"] for d in r["deduced"]} for r in runs])
        flips = len({d["uri"] for r in runs for d in r["deduced"]} - stable)

        rejected = reasoner.last_rejected
        claims = len(after["deduced"]) + rejected
        totals["claims"] += claims
        totals["rejected"] += rejected
        totals["deduced"] += len(after["deduced"])

        print(f"=== {name} -> {target}")
        print(f"    {after['required']} exigences coeur sur {after['required_all']}")
        print(f"    retrieval seul  {before['coverage_with_plausible']:>6.1%}")
        print(f"    + déduction     {after['coverage_with_deduced']:>6.1%}"
              f"   (+{len(after['deduced'])} compétences, {elapsed:.0f}s)")
        print(f"    revendications rejetées par le garde-fou : {rejected}/{claims}")
        print(f"    stabilité sur {repeats} passes : {len(stable)} constantes, "
              f"{flips} qui varient")
        for entry in after["deduced"]:
            print(f"       {entry['label'][:42]:<42} <- {entry['because'][0][:48]}")
        print()

        results[name] = {
            "target": target,
            "core_requirements": after["required"],
            "all_requirements": after["required_all"],
            "coverage_retrieval": before["coverage_with_plausible"],
            "coverage_with_deduction": after["coverage_with_deduced"],
            "deduced": [{"label": e["label"], "because": e["because"][0]}
                        for e in after["deduced"]],
            "rejected_claims": rejected,
            "stable_claims": len(stable),
            "unstable_claims": flips,
            "repeats": repeats,
            "seconds": round(elapsed, 1),
        }

    rate = totals["rejected"] / max(1, totals["claims"])
    if hasattr(reasoner, "cost_usd"):
        tokens_in, tokens_out = reasoner.total_usage
        print(f"coût réel : {tokens_in} tokens en entrée, {tokens_out} en sortie"
              f"  =  {reasoner.cost_usd():.4f} USD")
        totals["usd"] = round(reasoner.cost_usd(), 6)
        totals["tokens_in"], totals["tokens_out"] = tokens_in, tokens_out
    print("=" * 58)
    print(f"revendications du modèle : {totals['claims']}")
    print(f"  acceptées              : {totals['deduced']}")
    print(f"  rejetées (hors bornes) : {totals['rejected']}  ({rate:.0%})")
    print()
    print("Une revendication rejetée est un index que le prompt n'a jamais")
    print("proposé. Le modèle ne peut nommer aucune compétence : il ne peut que")
    print("pointer dans les listes fournies par le graphe, et tout ce qui sort")
    print("de ces listes est écarté avant d'atteindre l'étudiant.")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "model": reasoner.model, "graph": graph.backend,
        "backend": type(reasoner).__name__, "repeats": repeats,
        "per_cv": results, "totals": totals,
        "rejection_rate": round(rate, 3),
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwritten: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
