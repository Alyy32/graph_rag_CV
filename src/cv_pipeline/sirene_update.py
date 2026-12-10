"""Keeping our SIRENE base current: the day's changes from INSEE, every night.

Our base (company_base.py) is a monthly extraction of the register. INSEE
publishes every change the next morning, through its official API Sirene
(free key on portail-api.insee.fr, 30 requests a minute). Every night:

  1. read the establishments INSEE processed since the last run
     (dateDernierTraitementEtablissement -- about 22 000 a day for all of France);
  2. keep the ones that fit the base's rules (active, data shown, 6 employees
     or more, not a sole trader), drop from the base the ones that no longer do
     (closed, shrunk, data withdrawn);
  3. write them to sirene_changes.parquet next to the base: the base reads the
     two together, a change always winning over the monthly file.

When a new monthly file is put in data/external/sirene/incoming/, it is
checked (columns, size, coordinates) and replaces the base; the changes it
already contains are dropped. A broken file never replaces a good one.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "data" / "external" / "sirene"
BASE = FOLDER / "sirene_entreprises.parquet"
CHANGES = FOLDER / "sirene_changes.parquet"
INCOMING = FOLDER / "incoming"
STATE = FOLDER / "state.json"
API = "https://api.insee.fr/api-sirene/3.11/siret"
PAGE = 1000
PAUSE = 2.1                  # seconds between requests: the free plan allows 30 a minute
MAX_DAYS = 31                # beyond, the monthly file is the way to catch up
EMPLOYING = {"03", "11", "12", "21", "22", "31", "32", "41", "42", "51", "52", "53"}
COLUMNS = ["siret", "siren", "name", "acronym", "usual_name", "trade_names", "naf", "naf25", "naf_company",
           "headcount_code", "company_headcount_code", "category", "is_head_office", "street", "postcode",
           "town", "commune", "lat", "lon", "departement"]
# the first monthly file installed: the register of 1 December 2026
FIRST_BASE_DATE = "2026-12-01"


# ------------------------------------------------------------------ state
def read_state(path: Path = STATE) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"base_date": FIRST_BASE_DATE, "updated_until": f"{FIRST_BASE_DATE}T00:00:00"}


def write_state(state: dict, path: Path = STATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# ------------------------------------------------------------- INSEE API
def fetch_changes(since: str, until: str, key: str, get=None, pause: float = PAUSE, progress=None):
    """Every establishment INSEE processed in [since, until), page after page."""
    import httpx
    get = get or (lambda url, params, headers: httpx.get(url, params=params, headers=headers, timeout=90))
    headers = {"X-INSEE-Api-Key-Integration": key, "Accept": "application/json"}
    query = f"dateDernierTraitementEtablissement:[{since} TO {until}]"
    cursor, read = "*", 0
    while True:
        for attempt in range(4):
            response = get(API, {"q": query, "nombre": PAGE, "curseur": cursor}, headers)
            if response.status_code == 429:              # over the minute's quota: wait it out
                time.sleep(60)
                continue
            break
        if response.status_code == 404:                  # INSEE's answer for "nothing in this window"
            return
        response.raise_for_status()
        data = response.json()
        rows = data.get("etablissements") or []
        read += len(rows)
        yield from rows
        if progress:
            progress(read, (data.get("header") or {}).get("total"))
        following = (data.get("header") or {}).get("curseurSuivant")
        if not rows or not following or following == cursor:
            return
        cursor = following
        time.sleep(pause)


def _current(periods: list) -> dict:
    return next((p for p in periods or [] if not p.get("dateFin")), (periods or [{}])[0])


_TO_GPS = None


def _gps(x, y, commune: str):
    """Lambert-93 -> latitude, longitude (mainland France and Corsica only)."""
    global _TO_GPS
    if not x or not y or (commune or "").startswith("97"):
        return None, None
    try:
        if _TO_GPS is None:
            import pyproj
            _TO_GPS = pyproj.Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)
        lon, lat = _TO_GPS.transform(float(x), float(y))
        return round(lat, 6), round(lon, 6)
    except Exception:                                    # noqa: BLE001 - a missing point is fine
        return None, None


def _departement(commune: str) -> str:
    commune = commune or ""
    return commune[:3] if commune.startswith("97") else commune[:2]


def to_row(item: dict) -> dict | None:
    """The base's row for one establishment from the API, or None when it does not
    belong in the base (closed, data withdrawn, sole trader, fewer than 6 employees)."""
    unit, address = item.get("uniteLegale") or {}, item.get("adresseEtablissement") or {}
    period = _current(item.get("periodesEtablissement"))
    head = bool(item.get("etablissementSiege"))
    if unit.get("etatAdministratifUniteLegale") != "A" or unit.get("statutDiffusionUniteLegale") != "O":
        return None
    if str(unit.get("categorieJuridiqueUniteLegale") or "") == "1000" or not unit.get("denominationUniteLegale"):
        return None
    if period.get("etatAdministratifEtablissement") != "A" or item.get("statutDiffusionEtablissement") != "O":
        return None
    if not (item.get("trancheEffectifsEtablissement") in EMPLOYING
            or (head and unit.get("trancheEffectifsUniteLegale") in EMPLOYING)):
        return None
    commune = address.get("codeCommuneEtablissement") or ""
    lat, lon = _gps(address.get("coordonneeLambertAbscisseEtablissement"),
                    address.get("coordonneeLambertOrdonneeEtablissement"), commune)
    trade = " | ".join(x for x in (period.get("enseigne1Etablissement"), period.get("denominationUsuelleEtablissement")) if x)
    return {"siret": item["siret"], "siren": item["siren"], "name": unit.get("denominationUniteLegale"),
            "acronym": unit.get("sigleUniteLegale"), "usual_name": unit.get("denominationUsuelle1UniteLegale"),
            "trade_names": trade, "naf": period.get("activitePrincipaleEtablissement"),
            "naf25": item.get("activitePrincipaleNAF25Etablissement"),
            "naf_company": unit.get("activitePrincipaleUniteLegale"),
            "headcount_code": item.get("trancheEffectifsEtablissement"),
            "company_headcount_code": unit.get("trancheEffectifsUniteLegale"),
            "category": unit.get("categorieEntreprise"), "is_head_office": head,
            "street": " ".join(x for x in (address.get("numeroVoieEtablissement"), address.get("typeVoieEtablissement"),
                                           address.get("libelleVoieEtablissement")) if x),
            "postcode": address.get("codePostalEtablissement"), "town": address.get("libelleCommuneEtablissement"),
            "commune": commune, "lat": lat, "lon": lon, "departement": _departement(commune)}


# ------------------------------------------------------------ the changes
def _connect():
    import duckdb
    con = duckdb.connect()
    con.execute("SET memory_limit='1GB'; SET threads=2")
    return con


def _empty_changes(con):
    cols = ", ".join(f"{c} {'BOOLEAN' if c == 'is_head_office' else 'DOUBLE' if c in ('lat', 'lon') else 'VARCHAR'}"
                     for c in COLUMNS)
    con.execute(f"CREATE TABLE changes ({cols}, removed BOOLEAN, changed_at VARCHAR)")


def apply_changes(items, base: Path = BASE, changes: Path = CHANGES) -> dict:
    """Merge the API's establishments into sirene_changes.parquet; latest wins.
    Returns counts and the SIRENs that have no establishment left in the base."""
    con = _connect()
    if changes.exists():
        con.execute(f"CREATE TABLE changes AS SELECT * FROM read_parquet('{changes.as_posix()}')")
    else:
        _empty_changes(con)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    kept, gone = {}, {}
    for item in items:
        row = to_row(item)
        if row:
            kept[item["siret"]] = row
            gone.pop(item["siret"], None)
        else:
            gone[item["siret"]] = item.get("siren", "")
            kept.pop(item["siret"], None)
    known = set()
    if gone and base.exists():
        con.register("gone_df", _frame({"siret": list(gone)}))
        known = {r[0] for r in con.execute(
            f"SELECT siret FROM read_parquet('{base.as_posix()}') WHERE siret IN (SELECT siret FROM gone_df)"
            " UNION SELECT siret FROM changes WHERE siret IN (SELECT siret FROM gone_df) AND NOT removed").fetchall()}
    removed = {s: gone[s] for s in known}
    updates = [{**row, "removed": False, "changed_at": now} for row in kept.values()]
    updates += [{**{c: None for c in COLUMNS}, "siret": s, "siren": siren, "removed": True, "changed_at": now}
                for s, siren in removed.items()]
    if updates:
        con.register("new_df", _frame({k: [u[k] for u in updates] for k in COLUMNS + ["removed", "changed_at"]}))
        con.execute("DELETE FROM changes WHERE siret IN (SELECT siret FROM new_df)")
        con.execute(f"INSERT INTO changes SELECT {', '.join(COLUMNS)}, removed, changed_at FROM new_df")
    changes.parent.mkdir(parents=True, exist_ok=True)
    temporary = changes.with_suffix(".tmp.parquet")
    con.execute(f"COPY changes TO '{temporary.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    os.replace(temporary, changes)
    # companies with no establishment left: closed for the platform
    closed = []
    sirens = sorted({siren for siren in removed.values() if siren})
    if sirens:
        con.register("sirens_df", _frame({"siren": sirens}))
        still = {r[0] for r in con.execute(f"""
            SELECT DISTINCT siren FROM (
              SELECT siren, siret FROM read_parquet('{base.as_posix()}') WHERE siren IN (SELECT siren FROM sirens_df)
                AND siret NOT IN (SELECT siret FROM changes)
              UNION ALL SELECT siren, siret FROM changes WHERE NOT removed AND siren IN (SELECT siren FROM sirens_df))
        """).fetchall()} if base.exists() else set()
        closed = [s for s in sirens if s not in still]
    total = con.execute("SELECT count(*), count(*) FILTER (WHERE removed) FROM changes").fetchone()
    return {"read": len(kept) + len(gone), "upserted": len(kept), "removed": len(removed), "closed": closed,
            "changes_total": total[0], "removed_total": total[1]}


def _frame(columns: dict):
    import pyarrow as pa
    return pa.table(columns)


# --------------------------------------------------------- monthly file
def check_file(path: Path, minimum_rows: int = 300_000) -> str:
    """'' if the file can replace the base, else why not."""
    con = _connect()
    try:
        names = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')").fetchall()]
        missing = [c for c in COLUMNS if c not in names]
        if missing:
            return f"colonnes manquantes : {', '.join(missing)}"
        rows, located = con.execute(f"SELECT count(*), count(lat) FROM read_parquet('{path.as_posix()}')").fetchone()
    except Exception as problem:                         # noqa: BLE001 - unreadable file
        return f"fichier illisible : {problem}"
    if rows < minimum_rows:
        return f"seulement {rows} établissements (au moins {minimum_rows} attendus)"
    if located < 0.9 * rows:
        return f"seulement {located} établissements géolocalisés sur {rows}"
    return ""


def install(path: Path, base: Path = BASE, changes: Path = CHANGES, state_path: Path = STATE,
            base_date: str | None = None, minimum_rows: int = 300_000) -> str:
    """Replace the base by a new monthly file once it is checked. The previous
    base is kept as .previous; the changes are dropped (the new file has them)."""
    why = check_file(path, minimum_rows)
    if why:
        return why
    base.parent.mkdir(parents=True, exist_ok=True)
    if base.exists():
        shutil.copy2(base, base.with_suffix(".previous.parquet"))
    temporary = base.with_suffix(".new.parquet")
    shutil.copy2(path, temporary)
    os.replace(temporary, base)
    changes.unlink(missing_ok=True)
    date = base_date or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-01")
    state = read_state(state_path)
    state.update({"base_date": date, "updated_until": f"{date}T00:00:00",
                  "base_installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    write_state(state, state_path)
    return ""


def window(state: dict, now: datetime | None = None) -> tuple[str, str]:
    """[since, until) to ask INSEE for: from the last run to the start of this hour."""
    now = (now or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    since = datetime.fromisoformat(state["updated_until"]).replace(tzinfo=timezone.utc)
    if now - since > timedelta(days=MAX_DAYS):
        raise RuntimeError(f"dernière mise à jour il y a plus de {MAX_DAYS} jours : relance kaggle_llm/sirene.ipynb "
                           "et range le fichier dans data/external/sirene/incoming/")
    fmt = "%Y-%m-%dT%H:%M:%S"
    return since.strftime(fmt), now.replace(tzinfo=None).strftime(fmt)


__all__ = ["fetch_changes", "to_row", "apply_changes", "install", "check_file", "read_state", "write_state", "window"]
