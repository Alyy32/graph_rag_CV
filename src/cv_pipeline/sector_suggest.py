"""Sectors a job works in, suggested by the fine-tuned retriever.

The official ESCO-NACE crosswalk is sometimes too narrow and sometimes too broad:
"ingénieur mécanicien" is linked only to engineering firms (71.12), never to
machine makers; "ingénieur en énergie" only to 71.12, never to electricity
producers. The retriever trained on CV -> ESCO pairs reads the job (title and
first sentence of its ESCO description) and the 732 NAF rev. 2 labels of the
INSEE table, and the closest labels are added to the job's sectors.

Measured on 2026-12-13: mécanicien -> 25.62B Mécanique industrielle, 28.15Z
engrenages, 33.20B installation de machines; énergie -> 35.11Z production
d'électricité; biomédical -> 26.60Z équipements médicaux, 32.50A matériel
médico-chirurgical; comptable -> 69.20Z only. Mistakes happen (logistique also
drew "transports spatiaux"), so only labels close to the best one are kept,
at most a few, and they are shown as suggested, never as official.
"""
from __future__ import annotations

import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAF_TABLE = ROOT / "data" / "external" / "naf" / "Correspondances_inversees_NAF2025-NAFrev2.xlsx"
MIN_SCORE = 0.25         # below, a label is not about this job
MARGIN = 0.08            # kept: within this cosine of the closest label
TOP = 6                  # at most this many suggested codes

_LOCK = threading.Lock()
_CACHE: dict = {}


def naf_labels(path: Path = NAF_TABLE) -> list[tuple[str, str]]:
    """(code, label) of every NAF rev. 2 subclass, from INSEE's table."""
    if "labels" not in _CACHE:
        import pandas as pd
        table = pd.read_excel(path)
        code, label = table.columns[3], table.columns[4]           # the NAF rev. 2 columns
        rows = table.dropna(subset=[code, label]).drop_duplicates(code)
        _CACHE["labels"] = [(str(c).strip(), str(l).strip()) for c, l in zip(rows[code], rows[label])]
    return _CACHE["labels"]


def naf_label(code: str) -> str:
    """The INSEE name of a NAF rev. 2 code ('' when unknown or the table is missing)."""
    if "by_code" not in _CACHE:
        try:
            _CACHE["by_code"] = dict(naf_labels())
        except Exception:                                # noqa: BLE001 - a label is a nicety
            _CACHE["by_code"] = {}
    return _CACHE["by_code"].get(code or "", "")


def _vectors(encoder, labels):
    key = (id(encoder), len(labels), labels[0] if labels else None)
    if _CACHE.get("encoder") != key:
        _CACHE["vectors"] = encoder.encode([f"passage: {label}" for _, label in labels],
                                           normalize_embeddings=True, convert_to_numpy=True, batch_size=64)
        _CACHE["encoder"] = key
    return _CACHE["vectors"]


def suggest(title: str, description: str, encoder, labels=None) -> list[dict]:
    """The NAF codes whose label is closest to the job, best first: [{code, label, score}]."""
    if encoder is None or not (title or "").strip():
        return []
    with _LOCK:
        labels = labels or naf_labels()
        vectors = _vectors(encoder, labels)
    first = (description or "").split(". ")[0]
    query = encoder.encode([f"query: {title.split('/')[0].strip()}. {first}"],
                           normalize_embeddings=True, convert_to_numpy=True)[0]
    scores = vectors @ query
    order = scores.argsort()[::-1]
    best = float(scores[order[0]])
    out = []
    for i in order[:TOP]:
        score = float(scores[i])
        if score < MIN_SCORE or score < best - MARGIN:
            break
        out.append({"code": labels[i][0], "label": labels[i][1], "score": round(score, 3)})
    return out


__all__ = ["suggest", "naf_labels"]
