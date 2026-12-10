"""Wikidata, the free knowledge base of the Wikimedia Foundation (CC0 data).

Two uses, both through its public SPARQL endpoint:

  * official_sites(sirens) -- the website Wikidata gives for French companies
    by SIREN (property P1616 -> P856). It replaces a guess from the name by a
    site the company is known to own. Coverage, measured on 2026-12-10: about
    14 000 French companies, mostly large ones; small firms are rarely there.

  * companies_abroad(naf_codes, country) -- companies of a country whose
    industry (P452) carries a NACE rev 2 code (P4496) of the student's sector,
    with their website. This is what lets a student look beyond France.
    Coverage is uneven: thousands of companies for Germany, a few dozen for
    Tunisia. The page says so.

Each company abroad then goes through the same crawler as a French one: its
own site, robots.txt honoured, only an address the company published itself.
"""
from __future__ import annotations

import json
import time
import urllib.parse
from pathlib import Path

ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "PFE-Polytech-orientation/0.1 (projet etudiant; lecture de donnees ouvertes)"
TIMEOUT = 25.0
ROOT = Path(__file__).resolve().parents[2]
INDUSTRY_CACHE = ROOT / "models" / ".cache" / "wikidata_industries.json"

# Countries a student can choose besides France: ISO code -> (Wikidata item, name).
COUNTRIES = {
    "BE": ("Q31", "Belgique"), "CH": ("Q39", "Suisse"), "LU": ("Q32", "Luxembourg"),
    "DE": ("Q183", "Allemagne"), "ES": ("Q29", "Espagne"), "IT": ("Q38", "Italie"),
    "NL": ("Q55", "Pays-Bas"), "PT": ("Q45", "Portugal"), "IE": ("Q27", "Irlande"),
    "GB": ("Q145", "Royaume-Uni"), "CA": ("Q16", "Canada"), "TN": ("Q948", "Tunisie"),
    "MA": ("Q1028", "Maroc"),
}


def is_country(code: str | None) -> bool:
    return bool(code) and code.upper() in COUNTRIES


def user_agent() -> str:
    """Wikimedia's robot policy asks for a way to reach the operator: set
    WIKIDATA_CONTACT (an e-mail or a page) in .env for a public deployment."""
    import os
    contact = os.environ.get("WIKIDATA_CONTACT", "").strip()
    return USER_AGENT[:-1] + (f"; {contact})" if contact else ")")


def query(sparql: str, client=None) -> list[dict]:
    """Rows of a SPARQL query, each a {variable: value} dict. WIKIDATA=0 turns
    the source off (tests, or an outage)."""
    import os
    import urllib.request
    if os.environ.get("WIKIDATA", "1") == "0":
        raise RuntimeError("Wikidata désactivé (WIKIDATA=0)")
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": sparql, "format": "json"})
    request = urllib.request.Request(url, headers={"User-Agent": user_agent(),
                                                   "Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        rows = json.loads(response.read())["results"]["bindings"]
    return [{k: v["value"] for k, v in row.items()} for row in rows]


def official_sites(sirens, run=query) -> dict:
    """{siren: website} for the SIRENs Wikidata knows. Never raises: an
    unreachable Wikidata only means the name is guessed as before."""
    sirens = [s for s in dict.fromkeys(str(s) for s in sirens) if s.isdigit() and len(s) == 9]
    if not sirens:
        return {}
    values = " ".join(f'"{s}"' for s in sirens)
    try:
        rows = run(f"SELECT ?siren ?site WHERE {{ VALUES ?siren {{ {values} }} "
                   f"?c wdt:P1616 ?siren ; wdt:P856 ?site . }}")
    except Exception:                                    # noqa: BLE001 - optional source
        return {}
    out = {}
    for row in rows:
        out.setdefault(row["siren"], row["site"].rstrip("/"))
    return out


def industries(run=query, cache: Path = INDUSTRY_CACHE) -> dict:
    """{industry item: NACE code} for every Wikidata industry with a NACE code
    (a few hundred), cached on disk: it changes rarely."""
    if cache.exists() and time.time() - cache.stat().st_mtime < 30 * 86400:
        return json.loads(cache.read_text(encoding="utf-8"))
    rows = run("SELECT ?i ?code WHERE { ?i wdt:P4496 ?code . }")
    out = {row["i"].rsplit("/", 1)[-1]: row["code"] for row in rows}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def _naf_for(nace: str, naf_codes) -> str:
    """The student's NAF code this NACE code belongs to: '62.01' -> '62.01Z',
    '62.0' -> the first '62.0x' code. Groups and classes only: a division
    ('62') is too broad to say a company works in the student's field."""
    nace = nace.strip()
    if len(nace) < 4:
        return ""
    return next((code for code in naf_codes if code.startswith(nace)), "")


def companies_abroad(naf_codes, country: str, offset: int = 0, limit: int = 50,
                     run=query, known=None) -> list[dict]:
    """Companies of `country` in these sectors, shaped like the French register's
    results so the same crawler reads them. Ordered by item id for stable paging."""
    item, _ = COUNTRIES[country.upper()]
    table = known if known is not None else industries(run)
    chosen = {qid: _naf_for(code, naf_codes) for qid, code in table.items()}
    chosen = {qid: naf for qid, naf in chosen.items() if naf}
    if not chosen:
        return []
    values = " ".join(f"wd:{qid}" for qid in chosen)
    rows = run(f"""
        SELECT ?c (SAMPLE(?ind) AS ?i) (SAMPLE(?site) AS ?s) (SAMPLE(?label) AS ?n) (SAMPLE(?town) AS ?t) WHERE {{
          VALUES ?ind {{ {values} }}
          ?c wdt:P452 ?ind ; wdt:P17 wd:{item} ; wdt:P856 ?site .
          FILTER NOT EXISTS {{ ?c wdt:P576 ?dissolved }}
          OPTIONAL {{ ?c rdfs:label ?label . FILTER(LANG(?label) IN ("fr", "en")) }}
          OPTIONAL {{ ?c wdt:P159 ?hq . ?hq rdfs:label ?town . FILTER(LANG(?town) IN ("fr", "en")) }}
        }} GROUP BY ?c ORDER BY ?c LIMIT {limit} OFFSET {offset}""")
    out = []
    for row in rows:
        if not row.get("n"):
            continue
        out.append({"siren": "wd:" + row["c"].rsplit("/", 1)[-1], "nom_complet": row["n"],
                    "_website": row["s"].rstrip("/"), "_trusted": True, "_country": country.upper(),
                    "_city": row.get("t", ""), "activite_principale": chosen[row["i"].rsplit("/", 1)[-1]]})
    return out


__all__ = ["COUNTRIES", "is_country", "official_sites", "companies_abroad", "industries"]
