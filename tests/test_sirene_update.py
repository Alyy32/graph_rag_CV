"""Keeping the SIRENE base current: INSEE's daily changes, the monthly file, addresses checked again."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

duckdb = pytest.importorskip("duckdb")
pytest.importorskip("pyarrow")

from src.cv_pipeline import sirene_update as up
from src.cv_pipeline.company_base import CompanyBase
from tests.test_company_base import COLUMNS, ROWS


def item(siret, siren="111111111", name="ACME", state="A", unit_state="A", size="12", unit_size="12",
         legal=5710, head=True, diffusion="O", naf="62.01Z", commune="21231", postcode="21000", town="DIJON"):
    """One establishment as INSEE's API Sirene returns it."""
    return {"siret": siret, "siren": siren, "statutDiffusionEtablissement": diffusion,
            "trancheEffectifsEtablissement": size, "etablissementSiege": head,
            "activitePrincipaleNAF25Etablissement": None,
            "uniteLegale": {"etatAdministratifUniteLegale": unit_state, "statutDiffusionUniteLegale": "O",
                            "categorieJuridiqueUniteLegale": legal, "denominationUniteLegale": name,
                            "sigleUniteLegale": None, "denominationUsuelle1UniteLegale": None,
                            "activitePrincipaleUniteLegale": naf, "trancheEffectifsUniteLegale": unit_size,
                            "categorieEntreprise": "PME"},
            "adresseEtablissement": {"numeroVoieEtablissement": "3", "typeVoieEtablissement": "RUE",
                                     "libelleVoieEtablissement": "DES LILAS", "codePostalEtablissement": postcode,
                                     "libelleCommuneEtablissement": town, "codeCommuneEtablissement": commune,
                                     "coordonneeLambertAbscisseEtablissement": "853000",
                                     "coordonneeLambertOrdonneeEtablissement": "6694000"},
            "periodesEtablissement": [{"dateFin": None, "etatAdministratifEtablissement": state,
                                       "activitePrincipaleEtablissement": naf, "enseigne1Etablissement": "CODELAB",
                                       "denominationUsuelleEtablissement": None}]}


def test_the_base_rules_apply_to_each_change():
    row = up.to_row(item("11111111100011"))
    assert row["departement"] == "21" and row["trade_names"] == "CODELAB" and row["street"] == "3 RUE DES LILAS"
    assert 47 < row["lat"] < 48 and 4.5 < row["lon"] < 5.5                    # Lambert-93 -> GPS, Dijon
    assert up.to_row(item("1", state="F")) is None                             # establishment closed
    assert up.to_row(item("1", unit_state="C")) is None                        # company ceased
    assert up.to_row(item("1", legal=1000)) is None                            # a sole trader is a person
    assert up.to_row(item("1", diffusion="P")) is None                         # data not to be shown
    assert up.to_row(item("1", size="01", head=False)) is None                 # 1 or 2 employees
    assert up.to_row(item("1", size="NN", head=True, unit_size="21")) is not None   # head office of a 6+ company


@pytest.fixture
def files(tmp_path):
    base = tmp_path / "sirene_entreprises.parquet"
    con = duckdb.connect()
    types = {"is_head_office": "BOOLEAN", "lat": "DOUBLE", "lon": "DOUBLE"}
    names = COLUMNS.split(", ")
    con.execute(f"CREATE TABLE t ({', '.join(f'{c} {types.get(c, 'VARCHAR')}' for c in names)})")
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(ROWS[0]))})", ROWS)
    order = ", ".join(c if c in names else f"NULL AS {c}" for c in up.COLUMNS)
    con.execute(f"COPY (SELECT {order} FROM t) TO '{base.as_posix()}' (FORMAT PARQUET)")
    return base, tmp_path / "sirene_changes.parquet"


def test_changes_open_update_and_close_establishments(files):
    base, changes = files
    result = up.apply_changes([
        item("99999999900019", siren="999999999", name="NOUVELLE"),             # a new company
        item("22222222200012", siren="222222222", name="BETA", state="F"),      # Beta's only office closes
        item("33333333300021", siren="333333333", name="GAMMA", size="01", head=False),  # Gamma's Dijon office shrinks
        item("55555555500019", siren="555555555", state="F"),                   # closed, never in the base
    ], base, changes)
    assert (result["upserted"], result["removed"]) == (1, 2) and result["closed"] == ["222222222"]
    company_base = CompanyBase(base, changes)
    assert company_base.by_siren("999999999")["nom_complet"] == "NOUVELLE"
    assert company_base.by_siren("222222222") is None
    gamma = company_base.by_siren("333333333")
    assert [o["libelle_commune"] for o in gamma["matching_etablissements"]] == ["LYON"]   # Lyon office remains
    # a later change wins over an earlier one, and the base sees it without restarting
    up.apply_changes([item("99999999900019", siren="999999999", name="NOUVELLE SAS")], base, changes)
    assert company_base.by_siren("999999999")["nom_complet"] == "NOUVELLE SAS"


def test_a_new_monthly_file_replaces_the_base_only_when_it_is_sound(files, tmp_path):
    base, changes = files
    up.apply_changes([item("99999999900019", siren="999999999")], base, changes)
    state = tmp_path / "state.json"
    bad = tmp_path / "bad.parquet"
    duckdb.connect().execute(f"COPY (SELECT 1 AS siret) TO '{bad.as_posix()}' (FORMAT PARQUET)")
    assert "colonnes manquantes" in up.install(bad, base, changes, state)
    assert changes.exists()                                                    # nothing touched
    good = tmp_path / "new.parquet"
    good.write_bytes(base.read_bytes())
    assert "seulement" in up.install(good, base, changes, state)               # too few rows for France
    assert up.install(good, base, changes, state, base_date="2027-01-01", minimum_rows=3) == ""
    assert not changes.exists() and base.with_suffix(".previous.parquet").exists()
    assert json.loads(state.read_text())["updated_until"] == "2027-01-01T00:00:00"


def test_the_window_runs_from_the_last_run_and_refuses_a_month_of_gap():
    now = datetime(2026, 12, 11, 3, 17, tzinfo=timezone.utc)
    assert up.window({"updated_until": "2026-12-10T03:00:00"}, now) == ("2026-12-10T03:00:00", "2026-12-11T03:00:00")
    with pytest.raises(RuntimeError, match="sirene.ipynb"):
        up.window({"updated_until": "2026-10-01T00:00:00"}, now)


class Answer:
    def __init__(self, status, data=None):
        self.status_code, self.data = status, data

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def test_changes_are_read_page_after_page_with_the_key():
    pages = {"*": Answer(200, {"header": {"total": 3, "curseurSuivant": "B"}, "etablissements": [{"siret": "1"}, {"siret": "2"}]}),
             "B": Answer(200, {"header": {"total": 3, "curseurSuivant": "C"}, "etablissements": [{"siret": "3"}]}),
             "C": Answer(200, {"header": {"total": 3, "curseurSuivant": "C"}, "etablissements": []})}
    asked = []

    def get(url, params, headers):
        asked.append((params["curseur"], headers["X-INSEE-Api-Key-Integration"], params["q"]))
        return pages[params["curseur"]]
    found = list(up.fetch_changes("2026-12-09T00:00:00", "2026-12-10T00:00:00", "cle", get=get, pause=0))
    assert [f["siret"] for f in found] == ["1", "2", "3"]
    assert asked[0] == ("*", "cle", "dateDernierTraitementEtablissement:[2026-12-09T00:00:00 TO 2026-12-10T00:00:00]")
    assert list(up.fetch_changes("a", "b", "cle", get=lambda *a: Answer(404), pause=0)) == []    # nothing that day


def test_addresses_are_checked_again_and_downgraded_when_gone():
    from src.cv_pipeline.companies import recheck
    from tests.test_companies import PageFetcher

    class Graph:
        def __init__(self):
            self.stored, self.unverified = [], []

        def stale_companies(self, days, limit):
            return [{"siren": "123456789", "name": "ACME", "website": "https://acme.fr", "naf": "62.01Z",
                     "departement": "21", "address": "3 rue X 21000 DIJON", "city": "DIJON"},
                    {"siren": "987654321", "name": "BETA", "website": "https://beta.fr", "naf": "62.01Z",
                     "departement": "21", "address": "1 rue Y 21000 DIJON", "city": "DIJON"},
                    {"siren": "111222333", "name": "GONE", "website": "https://gone.fr", "naf": "62.01Z",
                     "departement": "21", "address": "", "city": "DIJON"}]

        def upsert_companies(self, leads):
            self.stored += leads

        def set_unverified(self, siren):
            self.unverified.append(siren)

    graph = Graph()
    fetcher = PageFetcher({"https://acme.fr": "ACME RCS 123 456 789 — rh@acme.fr",
                           "https://beta.fr": "Beta, 21000 Dijon — formulaire de contact"})
    done = recheck(graph, None, fetcher)
    assert done == {"checked": 3, "still": 1, "site_only": 1, "unverified": 1}
    assert [(lead.siren, lead.email) for lead in graph.stored] == [("123456789", "rh@acme.fr"), ("987654321", "")]
    assert graph.unverified == ["111222333"]


def test_the_platform_updates_when_the_last_run_is_old_enough():
    from backend.runtime import sirene_update_due
    now = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc).timestamp()
    assert sirene_update_due({}, now)                                             # never run
    assert not sirene_update_due({"last_run": "2026-12-11T01:00:00+00:00"}, now)  # 8 h ago
    assert sirene_update_due({"last_run": "2026-12-10T08:00:00+00:00"}, now)      # 25 h ago: PC was off


def test_crawl_results_are_read_last_line_wins_and_timeouts_are_left_for_later(tmp_path):
    from scripts.import_crawl import read
    path = tmp_path / "crawl_results.jsonl"
    lead = {"siren": "1", "name": "A", "email": "rh@a.fr", "website": "https://a.fr"}
    path.write_text("\n".join(json.dumps(r) for r in [
        {"siren": "1", "level": 3, "timeout": True, "lead": None},          # cut off in session 1 ...
        {"siren": "1", "level": 1, "timeout": False, "lead": lead},         # ... found in session 2
        {"siren": "2", "level": 2, "timeout": False, "lead": {**lead, "siren": "2", "email": ""}},
        {"siren": "3", "level": 3, "timeout": False, "lead": None},
        {"siren": "4", "level": 3, "timeout": True, "lead": None}]) + "\n", encoding="utf-8")
    leads, examined, counts = read(path)
    assert [l["siren"] for l in leads] == ["1", "2"] and sorted(examined) == ["1", "2", "3"]
    assert counts == {"1": 1, "2": 1, "3": 1, "timeout": 1}
