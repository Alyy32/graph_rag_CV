r"""Bring the Kaggle crawl's results (kaggle_llm/crawl.ipynb) into the graph.

    python -m scripts.import_crawl C:\Users\MSI\Downloads\crawl_results.jsonl

Level 1 (an address published on the company's site) and level 2 (the site
verified, no address) go into Neo4j like the platform's own finds; every
company examined is added to the ledger, so the local collector does not visit
it again. Companies the crawl had no time for (timeout) are left for later.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def read(path: Path):
    """(leads, examined SIRENs, counts) from a results file; the last line per company wins."""
    latest = {}
    with open(path, encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                row = json.loads(line)
                latest[row["siren"]] = row
    leads, examined = [], []
    counts = {"1": 0, "2": 0, "3": 0, "timeout": 0}
    for row in latest.values():
        if row.get("timeout") and not row.get("lead"):
            counts["timeout"] += 1
            continue
        examined.append(row["siren"])
        counts[str(row["level"])] += 1
        if row.get("lead"):
            leads.append(row["lead"])
    return leads, examined, counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("results", type=Path, nargs="+", help="one or several crawl_results*.jsonl")
    args = parser.parse_args(argv)
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from src.cv_pipeline.companies import CompanyLead, Ledger
    from src.cv_pipeline.graph import EscoGraph

    leads, examined, counts = [], [], {"1": 0, "2": 0, "3": 0, "timeout": 0}
    for path in args.results:
        more_leads, more_examined, more_counts = read(path)
        leads += more_leads
        examined += more_examined
        for key in counts:
            counts[key] += more_counts[key]
    print(f"{len(examined)} entreprises examinées : {counts['1']} avec adresse (niveau 1), "
          f"{counts['2']} avec site seul (niveau 2), {counts['3']} sans site vérifié ; "
          f"{counts['timeout']} à revoir (délai dépassé)")
    graph = EscoGraph()
    if graph.backend != "neo4j":
        print("Neo4j n'est pas joignable : lance-le, puis relance cette commande.")
        return 1
    fields = set(CompanyLead.__dataclass_fields__)
    rows = [{k: v for k, v in lead.items() if k in fields} for lead in leads]
    for start in range(0, len(rows), 500):
        graph.upsert_companies(rows[start:start + 500])
    ledger = Ledger()
    ledger.tried.update(examined)
    ledger.save()
    print(f"{len(rows)} entreprises écrites dans le graphe ; {len(examined)} notées comme examinées.")
    print("Niveaux dans le graphe :", graph.company_levels())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
