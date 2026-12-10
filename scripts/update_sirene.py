"""Night job: keep the companies current. Run it once a day (Windows task at 3 a.m.).

    python -m scripts.update_sirene                 # everything below
    python -m scripts.update_sirene --no-recheck    # only the register
    python -m scripts.update_sirene --recheck 300   # check more addresses tonight

1. A new monthly file in data/external/sirene/incoming/ (from kaggle_llm/sirene.ipynb)?
   Checked, then it replaces the base.
2. The register's changes since the last run, from INSEE's API Sirene
   (INSEE_API_KEY in .env): openings, closures, moves, headcounts.
3. Companies with no establishment left are marked closed in the graph.
4. Addresses verified the longest ago, and those students reported, are
   checked again on the companies' sites.
Everything is written to data/external/sirene/state.json, which the platform
shows ("à jour au ...").
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--no-recheck", action="store_true", help="skip checking the addresses again")
    parser.add_argument("--recheck", type=int, default=150, help="addresses to check again tonight")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    log = logging.getLogger("update")

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from src.cv_pipeline import sirene_update as up

    state = up.read_state()
    state["last_run"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # 1. a new monthly file
    up.INCOMING.mkdir(parents=True, exist_ok=True)
    for path in sorted(up.INCOMING.glob("*.parquet")):
        why = up.install(path)
        if why:
            log.warning("nouveau fichier %s refusé : %s", path.name, why)
            state["last_error"] = f"fichier mensuel refusé : {why}"
        else:
            log.info("nouvelle base installée depuis %s", path.name)
            path.unlink()
            state = up.read_state() | {"last_run": state["last_run"]}

    # 2. the day's changes
    key = os.environ.get("INSEE_API_KEY", "").strip()
    if not key:
        log.error("INSEE_API_KEY absente du .env : pas de mise à jour quotidienne")
        state["last_error"] = "clé INSEE absente"
    elif not up.BASE.exists():
        log.error("pas de base : lance kaggle_llm/sirene.ipynb d'abord")
        state["last_error"] = "base SIRENE absente"
    else:
        try:
            since, until = up.window(state)
            log.info("changements INSEE du %s au %s", since, until)
            items = list(up.fetch_changes(since, until, key, progress=lambda n, total: log.info("  %s / %s lus", n, total)))
            result = up.apply_changes(items)
            log.info("  %d lus, %d ajoutés ou modifiés, %d retirés, %d entreprises fermées",
                     result["read"], result["upserted"], result["removed"], len(result["closed"]))
            state.update({"updated_until": until, "last_changes": {k: v for k, v in result.items() if k != "closed"},
                          "last_error": ""})
            if result["closed"]:
                from src.cv_pipeline.graph import EscoGraph
                graph = EscoGraph()
                if graph.backend == "neo4j":
                    log.info("  %d entreprises fermées retirées des recommandations", graph.mark_closed(result["closed"]))
        except Exception as problem:                     # noqa: BLE001 - reported in the state
            log.exception("mise à jour INSEE en échec")
            state["last_error"] = str(problem)[:300]
    up.write_state(state)

    # 3. addresses checked again
    if not args.no_recheck:
        from src.cv_pipeline.companies import recheck
        from src.cv_pipeline.company_base import default_base
        from src.cv_pipeline.graph import EscoGraph
        graph = EscoGraph()
        if graph.backend == "neo4j":
            base = default_base()
            done = recheck(graph, base if base.available() else None, limit=args.recheck)
            log.info("adresses revérifiées : %s", done)
            state = up.read_state()
            state["last_recheck"] = {**done, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            up.write_state(state)
        else:
            log.warning("Neo4j injoignable : adresses non revérifiées")
    return 0 if not state.get("last_error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
