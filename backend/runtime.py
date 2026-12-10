"""The pipeline's heavy objects, built once and shared by every request.

Loading the models takes ~20 s and about 1 GB of GPU memory, so nothing is
built at import: the first request that needs an object builds it, and the
API warms them up in the background at start-up (`warm_up`). Every getter is
guarded by a lock, so two requests arriving during start-up do not load the
models twice.

The local model (qwen3.5:9b through Ollama) shares the 8 GB GPU with the
encoders. `GPU` serialises the steps that call it -- deduction, letters, the
advisor -- so two of them never fight for memory and push the model to the CPU.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.getLogger("pdfminer").setLevel(logging.ERROR)
logging.getLogger("neo4j").setLevel(logging.ERROR)

GPU = threading.Lock()
_lock = threading.RLock()
_objects: dict = {}
state = {"loading": False, "ready": False, "error": ""}


def _get(name, build):
    with _lock:
        if name not in _objects:
            _objects[name] = build()
        return _objects[name]


def matcher():
    from src.cv_pipeline.match import OccupationMatcher
    use_reranker = os.environ.get("USE_RERANKER", "1") not in ("0", "false", "no")
    return _get("matcher", lambda: OccupationMatcher(use_reranker=use_reranker))


def graph():
    return matcher().graph


def light_graph():
    """A graph connection that does not load the models, for /health."""
    from src.cv_pipeline.graph import EscoGraph
    return _get("light_graph", EscoGraph)


def extractor():
    def build():
        from src.cv_pipeline.skills import SkillExtractor
        reasoner = None
        if os.environ.get("REASONER_ENABLED", "1") not in ("0", "false", "no"):
            from src.cv_pipeline.reasoner import Reasoner
            reasoner = Reasoner()
            if not reasoner.available():
                logging.warning("deduction off: %s is not reachable through Ollama",
                                reasoner.model)
                reasoner = None
        return SkillExtractor(encoder=matcher().retriever, reasoner=reasoner)
    return _get("extractor", build)


def recommender():
    from src.cv_pipeline.companies import CompanyRecommender
    return _get("recommender", lambda: CompanyRecommender(graph()))


def agent():
    from src.cv_pipeline.agent import CareerAgent
    return _get("agent", lambda: CareerAgent(extractor(), graph(), matcher(),
                                             recommender=recommender()))


def tracker():
    from src.cv_pipeline.tracker import Tracker
    return _get("tracker", Tracker)


def reasoner():
    """The local model for letters: the extractor's when deduction is on."""
    existing = getattr(extractor(), "reasoner", None)
    if existing is not None:
        return existing
    from src.cv_pipeline.reasoner import Reasoner
    candidate = Reasoner()
    return candidate if candidate.available() else None


UPDATE_EVERY_HOURS = 20       # the register changes once a day
UPDATE_LOCK_HOURS = 3         # a run older than this is taken as dead


def sirene_update_due(state: dict, now: float | None = None) -> bool:
    """Is the last nightly update (scripts/update_sirene.py) old enough to run again?"""
    from datetime import datetime
    last = state.get("last_run")
    if not last:
        return True
    try:
        age = (now or time.time()) - datetime.fromisoformat(last).timestamp()
    except ValueError:
        return True
    return age > UPDATE_EVERY_HOURS * 3600


def start_sirene_updates(check_every: float = 3600):
    """Keep the companies current while the platform runs: no server, no 3 a.m.
    task. At start, then every hour, the update runs if the last one is more
    than UPDATE_EVERY_HOURS old -- days the PC was off are caught up in one go.
    A lock file keeps it from running twice (the platform and a manual run)."""
    def loop():
        from src.cv_pipeline import sirene_update as up
        lock = up.FOLDER / ".update.lock"
        while True:
            try:
                fresh_lock = lock.exists() and time.time() - lock.stat().st_mtime < UPDATE_LOCK_HOURS * 3600
                if up.BASE.exists() and not fresh_lock and sirene_update_due(up.read_state()):
                    lock.write_text(str(os.getpid()), encoding="utf-8")
                    try:
                        from scripts.update_sirene import main
                        logging.info("mise à jour SIRENE : début")
                        main(["--recheck", "60"])
                        logging.info("mise à jour SIRENE : fin")
                    finally:
                        lock.unlink(missing_ok=True)
            except Exception:                            # noqa: BLE001 - try again next hour
                logging.exception("SIRENE update failed")
            time.sleep(check_every)
    threading.Thread(target=loop, daemon=True, name="sirene-update").start()


def warm_up():
    """Load the models in the background, so the first click is not a 20 s wait."""
    def run():
        state["loading"] = True
        try:
            matcher()
            extractor()
            state["ready"] = True
        except Exception as problem:                     # noqa: BLE001 - reported by /health
            logging.exception("warm-up failed")
            state["error"] = f"{type(problem).__name__}: {problem}"
        finally:
            state["loading"] = False
    threading.Thread(target=run, daemon=True, name="warm-up").start()


# ----------------------------------------------------------------- display
def occupation_fr(uri: str, fallback: str = "") -> str:
    info = matcher().occupations.get(uri) or {}
    return info.get("title_fr") or info.get("title") or fallback or uri.rsplit("/", 1)[-1]


def skill_fr(label_en: str) -> str:
    """ESCO's French label for a skill named by its English label (display only)."""
    table = _get("skill_fr", lambda: {info["label"].lower(): info["label_fr"]
                                      for info in extractor().info.values()
                                      if info.get("label") and info.get("label_fr")})
    return table.get((label_en or "").lower(), label_en)
