"""Our own company base: the SIRENE register, extracted once on Kaggle.

kaggle_llm/sirene.ipynb downloads the whole register (INSEE, Licence Ouverte
2.0), keeps the active establishments with at least 6 employees of the
companies that allow their data to be shown, adds GPS coordinates, and writes
one file: data/external/sirene/sirene_entreprises.parquet.

This module reads that file with DuckDB (straight from disk, a few hundred MB
of memory at most) and answers like the public API recherche-entreprises.api.gouv.fr
-- same shape of results -- so the crawler takes either. The difference: no
quota, no network, answers in milliseconds, and an order the platform chooses
(nearest office first when a place is given).
"""
from __future__ import annotations

import math
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "data" / "external" / "sirene" / "sirene_entreprises.parquet"
PER_PAGE = 25
SOURCE = "Base Sirene des entreprises et de leurs établissements, INSEE, Licence Ouverte 2.0"


class CompanyBase:
    def __init__(self, path: Path | str = BASE, changes: Path | str | None = None):
        self.path = Path(path)
        # the nightly changes from INSEE (sirene_update.py), next to the monthly file
        self.changes = Path(changes) if changes else self.path.with_name("sirene_changes.parquet")
        self._con = None
        self._seen = None                              # (base, changes) modification times the view was built on
        self._lock = threading.Lock()                  # one DuckDB connection, used by threads in turn

    def available(self) -> bool:
        return self.path.exists() and self.path.stat().st_size > 0

    def _stamp(self):
        return tuple(p.stat().st_mtime if p.exists() else None for p in (self.path, self.changes))

    @property
    def con(self):
        if self._con is None:
            import duckdb
            self._con = duckdb.connect()
            self._con.execute("SET memory_limit='1GB'; SET threads=2")
        stamp = self._stamp()
        if stamp != self._seen:                        # first use, a new monthly file, or a night's changes
            base = f"read_parquet('{self.path.as_posix()}')"
            if self.changes.exists():
                changes = f"read_parquet('{self.changes.as_posix()}')"
                view = (f"SELECT * FROM {base} WHERE siret NOT IN (SELECT siret FROM {changes}) "
                        f"UNION ALL BY NAME SELECT * EXCLUDE (removed, changed_at) FROM {changes} WHERE NOT removed")
            else:
                view = f"SELECT * FROM {base}"
            self._con.execute(f"CREATE OR REPLACE VIEW sirene AS {view}")
            self._seen = stamp
        return self._con

    def _rows(self, sql: str, params: list) -> list[dict]:
        with self._lock:
            cursor = self.con.execute(sql, params)
            names = [d[0] for d in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

    # ------------------------------------------------------------- places
    def centre(self, departement: str) -> tuple[float, float] | None:
        """Where a departement's companies are, on average: the point distances start from."""
        rows = self._rows("SELECT avg(lat) AS lat, avg(lon) AS lon FROM sirene WHERE departement = ? AND lat IS NOT NULL",
                          [departement])
        return (rows[0]["lat"], rows[0]["lon"]) if rows and rows[0]["lat"] is not None else None

    def by_siren(self, siren: str) -> dict | None:
        """One company with all its offices in the base, shaped like the public API."""
        rows = self._rows("SELECT *, NULL AS km, NULL AS firm_km FROM sirene WHERE siren = ?", [siren])
        found = _as_api(rows)
        return found[0] if found else None

    # ------------------------------------------------------------- search
    def _where(self, naf_codes, departement, sirens=None):
        clauses, params = ["naf IN (SELECT unnest(?))"], [list(naf_codes)]
        if departement:
            clauses.append("departement = ?")
            params.append(departement)
        if sirens is not None:                          # only these companies (the verified ones)
            clauses.append("siren IN (SELECT unnest(?))")
            params.append(list(sirens))
        return " AND ".join(clauses), params

    def count(self, naf_codes, departement: str | None = None, sirens=None) -> int:
        where, params = self._where(naf_codes, departement, sirens)
        return int(self._rows(f"SELECT count(DISTINCT siren) AS n FROM sirene WHERE {where}", params)[0]["n"])

    def search(self, naf_codes, departement: str | None = None, page: int = 1, per_page: int = PER_PAGE,
               near: tuple[float, float] | None = None, sirens=None) -> tuple[list, int]:
        """One page of companies with an office in these activities (and this
        departement), shaped like recherche-entreprises results. Ordered by the
        distance of their nearest matching office to `near` when given, else
        by size (larger first: more likely to have a site and to take interns)."""
        codes = sorted(set(naf_codes))
        if not codes:
            return [], 0
        if sirens is not None and not sirens:
            return [], 0
        where, params = self._where(codes, departement, sirens)
        if near:
            # equirectangular distance in km: exact enough to sort offices
            distance = ("111.32 * sqrt(power(lat - ?, 2) + power((lon - ?) * cos(radians(?)), 2))")
            order_params = [near[0], near[1], near[0]]
        else:
            distance, order_params = "NULL", []
        total = self.count(codes, departement, sirens)
        rows = self._rows(f"""
            WITH offices AS (
              SELECT *, {distance} AS km FROM sirene WHERE {where}
            ), firms AS (
              SELECT siren, min(km) AS km, max(company_headcount_code) AS size FROM offices GROUP BY siren
              ORDER BY {'km NULLS LAST' if near else 'size DESC'}, siren
              LIMIT ? OFFSET ?
            )
            SELECT o.*, f.km AS firm_km FROM offices o JOIN firms f USING (siren)
            ORDER BY {'f.km NULLS LAST' if near else 'f.size DESC'}, o.siren, o.km NULLS LAST
        """, order_params + params + [per_page, (max(page, 1) - 1) * per_page])
        return _as_api(rows), max(1, math.ceil(total / per_page)) if total else 0

    def page_function(self, near_of=None):
        """search(codes, departement, page) for CompanyFinder: the same call as the public API."""
        def search(codes, departement, page):
            near = self.centre(departement) if (departement and near_of is None) else near_of
            return self.search(codes, departement, page, near=near)
        return search


def _office(row: dict) -> dict:
    names = [n.strip() for n in (row.get("trade_names") or "").split("|") if n.strip()]
    return {"siret": row["siret"], "code_postal": row.get("postcode") or "", "libelle_commune": row.get("town") or "",
            "adresse": " ".join(x for x in (row.get("street"), row.get("postcode"), row.get("town")) if x),
            "liste_enseignes": names, "latitude": row.get("lat"), "longitude": row.get("lon"),
            "activite_principale": row.get("naf"), "est_siege": bool(row.get("is_head_office")),
            "distance_km": None if row.get("km") is None else round(float(row["km"]), 1)}


def _as_api(rows: list[dict]) -> list[dict]:
    """Offices grouped by company, in the shape of recherche-entreprises results."""
    out, by_siren = [], {}
    for row in rows:
        firm = by_siren.get(row["siren"])
        if firm is None:
            name = row.get("name") or ""
            acronym = row.get("acronym") or ""
            firm = {"siren": row["siren"], "nom_raison_sociale": name, "sigle": acronym,
                    "nom_complet": f"{name} ({acronym})" if acronym and acronym != name else name,
                    "activite_principale": row.get("naf_company") or row.get("naf"),
                    "tranche_effectif_salarie": row.get("company_headcount_code") or row.get("headcount_code"),
                    "categorie_entreprise": row.get("category"), "siege": {}, "matching_etablissements": [],
                    "distance_km": None if row.get("firm_km") is None else round(float(row["firm_km"]), 1),
                    "_source": "base"}
            if row.get("usual_name"):
                firm["siege"]["liste_enseignes"] = [row["usual_name"]]
            by_siren[row["siren"]] = firm
            out.append(firm)
        office = _office(row)
        if office["est_siege"]:
            firm["siege"] = {**office, "liste_enseignes": office["liste_enseignes"]
                             + list(firm["siege"].get("liste_enseignes") or [])}
        firm["matching_etablissements"].append(office)
    return out


_BASE: CompanyBase | None = None


def default_base() -> CompanyBase:
    global _BASE
    if _BASE is None:
        _BASE = CompanyBase()
    return _BASE


__all__ = ["CompanyBase", "default_base", "BASE", "SOURCE"]
