"""Merge the O*NET technology catalogue into the ESCO graph in Neo4j.

ESCO stays the backbone: occupations, competences, hierarchy, and the label
space the retrieval model was trained on. O*NET hangs off it, supplying the
software products ESCO deliberately does not classify.

    (:Tech {name, unspsc, hot, in_demand, onet_occupations})
        -[:IN_CATEGORY]-> (:TechCategory {unspsc, title})
        -[:IMPLEMENTS]->  (:ESCO:Skill)

Only the 135 categories are linked to ESCO, not the 8,768 products, and those
links come from data/external/onet/category_to_esco.csv -- proposed by the model
with scripts/propose_onet_crosswalk.py and validated by hand. Without that file
the technologies still load and are recognised in CVs; they simply do not reach
an ESCO skill yet.

    python scripts/import_onet.py            # load, then report what is linked
    python scripts/import_onet.py --dry-run  # report only
    python scripts/import_onet.py --clear    # remove the O*NET layer

Data: O*NET 29.1 Database, U.S. Department of Labor / Employment and Training
Administration, used under CC BY 4.0. ESCO nodes are not modified.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ONET = ROOT / "data" / "external" / "onet" / "technology_skills.txt"
CROSSWALK = ROOT / "data" / "external" / "onet" / "category_to_esco.csv"
BATCH = 1000


def read_technologies(path=ONET):
    """Technology name -> record, aggregated over the (occupation, tech) rows."""
    out: dict[str, dict] = {}
    with Path(path).open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            name = (row.get("Example") or "").strip()
            if not name:
                continue
            entry = out.setdefault(name, {
                "name": name,
                "category": (row.get("Commodity Title") or "").strip(),
                "unspsc": (row.get("Commodity Code") or "").strip(),
                "hot": False, "in_demand": False, "onet_occupations": 0,
            })
            entry["onet_occupations"] += 1
            entry["hot"] = entry["hot"] or (row.get("Hot Technology") or "") == "Y"
            entry["in_demand"] = entry["in_demand"] or (row.get("In Demand") or "") == "Y"
    return out


def read_crosswalk(path=CROSSWALK):
    """Validated category -> ESCO skill URI. Rows marked SKIP or empty are ignored."""
    path = Path(path)
    if not path.exists():
        return {}
    out = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            category = (row.get("category") or "").strip()
            chosen = (row.get("chosen_esco_uri") or "").strip()
            if category and chosen and chosen.upper() != "SKIP":
                out[category] = chosen
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--clear", action="store_true", help="remove the O*NET layer")
    args = parser.parse_args()

    from src.cv_pipeline.graph import EscoGraph

    graph = EscoGraph(prefer_neo4j=True)
    if graph.backend != "neo4j":
        print(f"Neo4j unreachable ({graph.neo4j_error}). Start the database first.")
        return 1

    try:
        if args.clear:
            graph._run("MATCH (t:Tech) DETACH DELETE t")
            graph._run("MATCH (c:TechCategory) DETACH DELETE c")
            print("O*NET layer removed; ESCO untouched.")
            return 0

        if not ONET.exists():
            print(f"missing {ONET}")
            return 1

        technologies = read_technologies()
        crosswalk = read_crosswalk()
        by_category = defaultdict(list)
        for entry in technologies.values():
            by_category[entry["category"]].append(entry["name"])

        print(f"{len(technologies)} technologies in {len(by_category)} categories")
        print(f"{len(crosswalk)} categories mapped to ESCO"
              + ("" if crosswalk else f"  (no {CROSSWALK.name}; run "
                                      f"scripts/propose_onet_crosswalk.py first)"))
        reachable = sum(len(names) for category, names in by_category.items()
                        if category in crosswalk)
        print(f"{reachable} technologies would reach an ESCO skill")
        if args.dry_run:
            return 0

        graph._run("CREATE CONSTRAINT tech_name IF NOT EXISTS "
                   "FOR (t:Tech) REQUIRE t.name IS UNIQUE")
        graph._run("CREATE CONSTRAINT techcat_title IF NOT EXISTS "
                   "FOR (c:TechCategory) REQUIRE c.title IS UNIQUE")

        rows = list(technologies.values())
        for start in range(0, len(rows), BATCH):
            graph._run(
                """
                UNWIND $rows AS row
                MERGE (t:Tech {name: row.name})
                SET t.unspsc = row.unspsc, t.hot = row.hot,
                    t.in_demand = row.in_demand,
                    t.onet_occupations = row.onet_occupations
                MERGE (c:TechCategory {title: row.category})
                SET c.unspsc = row.unspsc
                MERGE (t)-[:IN_CATEGORY]->(c)
                """,
                rows=rows[start:start + BATCH])
            print(f"  {min(start + BATCH, len(rows))}/{len(rows)}", flush=True)

        if crosswalk:
            linked = graph._run(
                """
                UNWIND $pairs AS pair
                MATCH (c:TechCategory {title: pair.category})
                MATCH (s:ESCO:Skill {uri: pair.uri})
                MERGE (c)-[:IMPLEMENTS]->(s)
                RETURN count(*) AS n
                """,
                pairs=[{"category": k, "uri": v} for k, v in crosswalk.items()])
            print(f"IMPLEMENTS edges: {linked[0]['n'] if linked else 0}")

        stats = graph._run(
            """
            MATCH (t:Tech) WITH count(t) AS techs
            MATCH (c:TechCategory) WITH techs, count(c) AS categories
            OPTIONAL MATCH (:TechCategory)-[i:IMPLEMENTS]->(:ESCO:Skill)
            RETURN techs, categories, count(i) AS implements
            """)
        print(f"in graph: {stats[0] if stats else 'nothing'}")
        return 0
    finally:
        graph.close()


if __name__ == "__main__":
    raise SystemExit(main())
