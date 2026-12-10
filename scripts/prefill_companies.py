"""Fill the graph with companies ahead of time, field by field, place by place.

The platform collects companies when a student searches, at about one usable
company every 30 seconds (most sites publish no address). This script does the
same work in advance -- for the jobs Polytech students aim at, in the
departements (and countries) they look in -- so a search reads the graph at
once instead of waiting on the crawl. It runs for as long as it is allowed to,
and can be stopped and started again: every company examined is remembered
(data/platform/companies_tried.json), so nothing is crawled twice.

    python -m scripts.prefill_companies                       # defaults below
    python -m scripts.prefill_companies --hours 6 --departements 21,75,69
    python -m scripts.prefill_companies --jobs "data scientist" --countries DE,BE

Needs Neo4j running. No model is loaded: jobs are found by their ESCO name in
the graph, so the script can run next to the platform on a small machine.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

JOBS = [   # ESCO names (French) of the jobs Polytech students aim at
    "développeur de logiciels", "scientifique des données", "ingénieur réseau",
    "ingénieur en mécanique", "ingénieur en électronique", "ingénieur en automatismes",
    "ingénieur travaux", "ingénieur matériaux", "ingénieur qualité", "ingénieur chimiste",
    "ingénieur en énergie", "chef de projet informatique", "ingénieur biomédical", "ingénieur logistique",
    "administrateur sécurité informatique",
]
DEPARTEMENTS = ["21", "75", "92", "69", "13", "31", "33", "44", "59", "67", "35", "34", "38", "06",
                "25", "71", "89", "58", "39", "70", "90", "51", "10", "52"]
PER_PLACE = 20


def occupation_by_name(graph, title: str) -> dict | None:
    """The ESCO occupation named `title` (French name or one of its variants),
    else the shortest one whose name contains it."""
    rows = graph._run(
        """
        MATCH (o:ESCO:Occupation)
        WITH o, split(toLower(coalesce(o.preferredLabel_fr, '')), '/')[0] AS name,
             [x IN split(toLower(coalesce(o.altLabels_fr, '')), '
') | trim(x)] AS variants
        WHERE name = $t OR $t IN variants OR name CONTAINS $t
        RETURN o.uri AS uri, o.preferredLabel_fr AS title,
               CASE WHEN name = $t THEN 0 WHEN $t IN variants THEN 1 ELSE 2 END AS rank
        ORDER BY rank, size(name) LIMIT 1
        """, t=title.strip().lower())
    return rows[0] if rows else None


def count_companies(graph) -> int:
    rows = graph._run("MATCH (c:Company) WHERE coalesce(c.email, '') <> '' RETURN count(c) AS n")
    return int(rows[0]["n"]) if rows else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--jobs", default=",".join(JOBS), help="job titles, comma-separated")
    parser.add_argument("--departements", default=",".join(DEPARTEMENTS))
    parser.add_argument("--countries", default="", help="ISO codes abroad, e.g. DE,BE,CH")
    parser.add_argument("--per", type=int, default=PER_PLACE, help="new companies wanted per job and place")
    parser.add_argument("--hours", type=float, default=0, help="stop after this long (0: run through)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    log = logging.getLogger("prefill")

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from src.cv_pipeline.companies import CompanyFinder
    from src.cv_pipeline.graph import EscoGraph
    graph = EscoGraph()
    if graph.backend != "neo4j":
        log.error("Neo4j n'est pas joignable : lance-le d'abord.")
        return 1
    finder = CompanyFinder()
    deadline = time.time() + args.hours * 3600 if args.hours else float("inf")
    places = [p.strip().upper() for p in args.departements.split(",") if p.strip()]
    places += [c.strip().upper() for c in args.countries.split(",") if c.strip()]
    start = count_companies(graph)
    log.info("départ : %d entreprises dans le graphe", start)

    for job in [j.strip() for j in args.jobs.split(",") if j.strip()]:
        occupation = occupation_by_name(graph, job)
        if not occupation:
            log.warning("%s : aucun métier ESCO de ce nom", job)
            continue
        codes = graph.naf_codes_for([occupation["uri"]])[:12]
        if not codes:
            log.warning("%s -> %s : aucun secteur NAF", job, occupation["title"])
            continue
        log.info("%s -> %s (%d codes NAF)", job, occupation["title"], len(codes))
        for place in places:
            if time.time() > deadline:
                log.info("durée écoulée : arrêt")
                break
            began = time.time()
            result = finder.collect(codes, place, needed=args.per)
            added = graph.upsert_companies(result["leads"])
            graph.upsert_companies(result.get("sites", []))      # level 2: site verified, no address
            log.info("  %-4s +%d (sur %d examinées, %.0f s)%s", place, added, result["tried"],
                     time.time() - began, " · secteur épuisé ici" if result.get("exhausted") else "")
            finder.fetcher.clear()                       # the page cache is only for one run
        if time.time() > deadline:
            break
    log.info("fin : %d entreprises dans le graphe (+%d)", count_companies(graph), count_companies(graph) - start)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
