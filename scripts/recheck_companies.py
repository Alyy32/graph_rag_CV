"""Recheck every company stored in the graph against the current rules.

Companies are collected once and then served from Neo4j. When the collection
rules get stricter -- the site must show the company's SIREN or one of its
postcodes or towns, not just its name -- the ones stored under the old rules
must be checked again, or a namesake site keeps being recommended.

For each stored company this looks it up again in the official register by
SIREN, reruns `find_contact`, and then either refreshes the node (address,
headcount, email) or removes it. Nothing is guessed: a company whose site no
longer passes is deleted, not patched.

    python scripts/recheck_companies.py            # report and apply
    python scripts/recheck_companies.py --dry-run  # report only
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.getLogger("neo4j").setLevel(logging.ERROR)

from src.cv_pipeline.companies import API, USER_AGENT, Fetcher, find_contact  # noqa: E402
from src.cv_pipeline.graph import EscoGraph  # noqa: E402

OUT = ROOT / "report" / "metrics" / "companies_recheck.json"


def register_entry(client, company: dict) -> dict | None:
    """The register's entry for this company, with the office it was found by.

    A search by SIREN returns the company but no matching office, so the
    Mirebeau office of a Doubs firm would fall back to its Doubs headquarters.
    Searching the way it was found (name, activity code, département) brings
    the office back; the SIREN search is the fallback.
    """
    siren, dep = str(company["siren"]), company.get("departement") or None
    name = (company.get("name") or "").split("(", 1)[0].strip()
    attempts = [{"q": name, "activite_principale": company.get("naf"), "departement": dep},
                {"q": siren, "departement": dep}]
    for params in attempts:
        params = {k: v for k, v in params.items() if v}
        response = client.get(API, params={**params, "per_page": 25})
        response.raise_for_status()
        time.sleep(0.15)                              # the register allows ~7 req/s
        for result in response.json().get("results") or []:
            if str(result.get("siren")) == siren:
                return result
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    import httpx
    graph = EscoGraph()
    stored = graph._run("MATCH (c:Company) RETURN c {.*} AS c ORDER BY c.siren")
    stored = [row["c"] for row in stored]
    print(f"{len(stored)} companies in the graph")
    fetcher = Fetcher()
    kept, removed, refreshed = [], [], []
    with httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}) as client:
        for company in stored:
            siren, dep = str(company["siren"]), company.get("departement") or None
            entry = register_entry(client, company)
            if entry is not None:
                entry["_sector"] = company.get("sector", "")
            lead = find_contact(entry, fetcher, dep) if entry else None
            if lead is None:
                removed.append({"siren": siren, "name": company.get("name"),
                                "website": company.get("website"),
                                "reason": "plus au registre" if entry is None else
                                          "site sans SIREN ni adresse de l'entreprise"})
                print(f"  remove {company.get('name')!r} {company.get('website')}")
                continue
            kept.append(lead.as_dict())
            if lead.email != company.get("email"):
                refreshed.append({"siren": siren, "before": company.get("email"),
                                  "after": lead.email})
            print(f"  keep   {lead.name!r} {lead.city} | {lead.address} | {lead.headcount}")
    if not args.dry_run:
        graph.upsert_companies(kept)
        if removed:
            graph._run("MATCH (c:Company) WHERE c.siren IN $sirens DETACH DELETE c",
                       sirens=[r["siren"] for r in removed])
    fetcher.clear()
    summary = {"stored": len(stored), "kept": len(kept), "removed": removed,
               "email_changed": refreshed,
               "with_address": sum(bool(k["address"]) for k in kept),
               "with_headcount": sum(bool(k["headcount"]) for k in kept),
               "applied": not args.dry_run}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in summary.items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
