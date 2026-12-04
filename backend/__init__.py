"""HTTP API over the GraphRAG pipeline, for the Angular interface (frontend/)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# .env first: the pipeline reads REASONER_URL / REASONER_MODEL / REASONER_API_KEY when it is
# imported, so a model hosted elsewhere is only used if the file has been read by then.
from src.cv_pipeline.graph import _load_env  # noqa: E402

_load_env()
