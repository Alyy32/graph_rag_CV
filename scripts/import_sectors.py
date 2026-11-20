"""Load the occupation -> sector -> activity-code links into Neo4j.

Objective 4 recommends companies, and for the recommendation to be GraphRAG and
not a side lookup, the path from a student's skills to a company has to live in
the graph. This adds the middle of that path, from two official tables only:

    (:ESCO:Occupation)-[:IN_SECTOR]->(:Sector {code: "K62.1"})
                                       -[:INCLUDES]->(:NAF {code: "62.01Z"})

    ESCO-NACE rev 2.1 crosswalk           European Commission, ESCO v1.2
    NAF 2025 -> NAF rev 2 inverse table   INSEE, October 2026 edition

NACE rev 2.1 and NAF 2025 share their numbering, so a Sector's codes are found
by prefix in INSEE's table, which then gives the NAF rev 2 codes that French
company records -- and the company search API -- still use until 2027.
Companies attach later with (:Company)-[:CODED_AS]->(:NAF).

Idempotent: MERGE throughout, so running it twice changes nothing.

    python scripts/import_sectors.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BATCH = 500


def main() -> int:
    from src.cv_pipeline.companies import SectorMap
    from src.cv_pipeline.graph import EscoGraph

    graph = EscoGraph()
    if graph.backend != "neo4j":
        print(f"Neo4j unreachable ({getattr(graph, 'neo4j_error', '')}); start it first")
        return 1

    sector_map = SectorMap()._load()
    sectors, naf_codes, links = {}, set(), []
    for occupation_uri, entries in sector_map.items():
        for entry in entries:
            sectors[entry["nace"]] = {"code": entry["nace"], "label": entry["label"],
                                      "naf": entry["naf_rev2"]}
            naf_codes.update(entry["naf_rev2"])
            links.append({"uri": occupation_uri, "code": entry["nace"]})
    print(f"{len(sectors)} sectors, {len(naf_codes)} NAF rev 2 codes, "
          f"{len(links)} occupation-sector links")

    graph._run("CREATE CONSTRAINT sector_code IF NOT EXISTS "
               "FOR (s:Sector) REQUIRE s.code IS UNIQUE")
    graph._run("CREATE CONSTRAINT naf_code IF NOT EXISTS "
               "FOR (n:NAF) REQUIRE n.code IS UNIQUE")

    rows = list(sectors.values())
    for start in range(0, len(rows), BATCH):
        graph._run("""
            UNWIND $rows AS row
            MERGE (s:Sector {code: row.code})
              SET s.label_fr = row.label, s.source = 'ESCO-NACE rev 2.1 crosswalk'
            WITH s, row
            UNWIND row.naf AS naf
            MERGE (n:NAF {code: naf})
            MERGE (s)-[:INCLUDES]->(n)
            """, rows=rows[start:start + BATCH])

    for start in range(0, len(links), BATCH):
        graph._run("""
            UNWIND $rows AS row
            MATCH (o:ESCO:Occupation {uri: row.uri})
            MATCH (s:Sector {code: row.code})
            MERGE (o)-[:IN_SECTOR]->(s)
            """, rows=links[start:start + BATCH])

    counts = graph._run("""
        MATCH (s:Sector) WITH count(s) AS sectors
        MATCH (n:NAF) WITH sectors, count(n) AS naf
        MATCH ()-[r:IN_SECTOR]->() WITH sectors, naf, count(r) AS in_sector
        MATCH ()-[i:INCLUDES]->()
        RETURN sectors, naf, in_sector, count(i) AS includes""")[0]
    linked = graph._run("""
        MATCH (o:ESCO:Occupation) WITH count(o) AS total
        MATCH (o:ESCO:Occupation)-[:IN_SECTOR]->()
        RETURN total, count(DISTINCT o) AS with_sector""")[0]
    print(f"in Neo4j: {counts['sectors']} Sector, {counts['naf']} NAF, "
          f"{counts['in_sector']} IN_SECTOR, {counts['includes']} INCLUDES")
    print(f"occupations with a sector: {linked['with_sector']} of {linked['total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
