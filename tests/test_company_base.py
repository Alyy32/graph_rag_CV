"""Our own company base (the SIRENE register extracted on Kaggle), read with DuckDB."""
from __future__ import annotations

import pytest

duckdb = pytest.importorskip("duckdb")

from src.cv_pipeline.company_base import CompanyBase

# (siret, siren, name, acronym, usual name, trade names, naf, company naf, office size, company size,
#  head office, street, postcode, town, departement, lat, lon)
ROWS = [
    ("11111111100011", "111111111", "ACME", "ACM", None, "CODELAB", "62.01Z", "62.01Z", "12", "12", True,
     "3 RUE DES LILAS", "21000", "DIJON", "21", 47.32, 5.04),
    ("22222222200012", "222222222", "BETA INFORMATIQUE", None, None, "", "62.02A", "62.02A", "21", "21", True,
     "1 RUE X", "21200", "BEAUNE", "21", 47.02, 4.84),
    ("33333333300013", "333333333", "GAMMA", None, None, "", "62.01Z", "62.01Z", "11", "42", False,
     "8 BD Y", "69003", "LYON", "69", 45.76, 4.85),
    ("33333333300021", "333333333", "GAMMA", None, None, "GAMMA DIJON", "62.01Z", "62.01Z", "03", "42", False,
     "2 AV Z", "21000", "DIJON", "21", 47.33, 5.03),
    ("44444444400014", "444444444", "DELTA CHIMIE", None, None, "", "20.14Z", "20.14Z", "12", "12", True,
     "5 RUE W", "21000", "DIJON", "21", 47.31, 5.05),
]
COLUMNS = ("siret, siren, name, acronym, usual_name, trade_names, naf, naf_company, headcount_code, "
           "company_headcount_code, is_head_office, street, postcode, town, departement, lat, lon")


@pytest.fixture
def base(tmp_path):
    path = tmp_path / "sirene_entreprises.parquet"
    con = duckdb.connect()
    con.execute(f"CREATE TABLE t ({', '.join(c + (' BOOLEAN' if c == 'is_head_office' else ' DOUBLE' if c in ('lat', 'lon') else ' VARCHAR') for c in COLUMNS.split(', '))})")
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(ROWS[0]))})", ROWS)
    con.execute(f"COPY t TO '{path.as_posix()}' (FORMAT PARQUET)")
    return CompanyBase(path)


def test_results_have_the_public_apis_shape(base):
    results, pages = base.search(["62.01Z", "62.02A"], "21")
    assert pages == 1 and {r["siren"] for r in results} == {"111111111", "222222222", "333333333"}
    acme = next(r for r in results if r["siren"] == "111111111")
    assert acme["nom_complet"] == "ACME (ACM)" and acme["sigle"] == "ACM"
    assert acme["siege"]["code_postal"] == "21000" and acme["siege"]["liste_enseignes"] == ["CODELAB"]
    gamma = next(r for r in results if r["siren"] == "333333333")
    assert [o["libelle_commune"] for o in gamma["matching_etablissements"]] == ["DIJON"]   # only the Dijon office
    assert base.count(["20.14Z"]) == 1 and base.count(["62.01Z"]) == 2


def test_nearest_offices_come_first_and_pages_follow(base):
    dijon = (47.32, 5.04)
    results, pages = base.search(["62.01Z", "62.02A"], None, page=1, per_page=2, near=dijon)
    assert pages == 2 and [r["siren"] for r in results] == ["111111111", "333333333"]   # Gamma has a Dijon office
    assert results[1]["distance_km"] < 2
    rest, _ = base.search(["62.01Z", "62.02A"], None, page=2, per_page=2, near=dijon)
    assert [r["siren"] for r in rest] == ["222222222"]                                  # Beaune, ~40 km


def test_without_a_place_larger_companies_come_first(base):
    results, _ = base.search(["62.01Z"], None)
    assert [r["siren"] for r in results] == ["333333333", "111111111"]


def test_the_finder_reads_the_base_through_the_same_call_as_the_api(base, tmp_path):
    from src.cv_pipeline.companies import CompanyFinder, Ledger
    search = base.page_function()
    results, pages = search(["62.01Z"], "21", 1)
    assert {r["siren"] for r in results} == {"111111111", "333333333"} and pages == 1
    assert base.centre("21")[0] == pytest.approx(47.245, abs=0.001)
    finder = CompanyFinder(ledger=Ledger(tmp_path / "l.json"), search=search, sites=lambda s: {})
    assert finder.search is search


def test_the_api_says_how_to_get_the_base_when_it_is_missing(mongo, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main
    from src.cv_pipeline import company_base
    monkeypatch.setattr(company_base, "_BASE", CompanyBase(tmp_path / "absent.parquet"))
    client = TestClient(main.app)
    client.post("/api/auth/register", json={"email": "ali@test.fr", "password": "un-mot-de-passe-long"})
    answer = client.get("/api/v1/companies", params={"naf": "62.01Z"})
    assert answer.status_code == 503 and "sirene.ipynb" in answer.json()["detail"]


# ------------------------------------------------------------------ catalogue
class FakeGraph:
    """Occupation -> NAF codes, the verified companies, the closest jobs."""

    def __init__(self, known=None, related=()):
        self.known, self.related = known or {}, list(related)

    def naf_codes_for(self, uris):
        return {"job:dev": ["62.01Z", "62.02A"], "job:chem": ["20.14Z"], "job:near": ["62.01Z", "20.14Z"]}[uris[0]]

    def related_occupations(self, uri, limit=6):
        return self.related

    def companies_by_siren(self, sirens):
        return {s: self.known[s] for s in sirens if s in self.known}

    def verified_sirens(self, codes):
        return [s for s, c in self.known.items() if c.get("email") or c.get("website")]


# every company of the base with a verified site: the catalogue lists only those a student can apply to
SITES = {s: {"email": "", "website": f"https://{s}.fr", "source_page": f"https://{s}.fr"}
         for s in ("111111111", "222222222", "333333333", "444444444")}


def test_the_catalogue_ranks_by_place_then_level_then_distance(base):
    from src.cv_pipeline.companies import CompanyRecommender
    graph = FakeGraph(known={"222222222": {"email": "rh@beta.fr", "email_kind": "recrutement",
                                           "website": "https://beta.fr", "source_page": "https://beta.fr/jobs"},
                             "333333333": {"email": "", "website": "https://gamma.fr",
                                           "source_page": "https://gamma.fr/carrieres"}})
    out = CompanyRecommender(graph).catalogue({"uri": "job:dev", "title": "développeur"}, "21", base=base)
    rows = out["companies"]
    # ACME is only in the register: not listed (the student could not apply from the platform)
    assert out["total"] == 2 and out["levels"] == {"1": 1, "2": 1, "3": 0}
    assert [(r["name"], r["level"], r["band"]) for r in rows] == [("BETA INFORMATIQUE", 1, 0), ("GAMMA", 2, 0)]
    assert rows[0]["mailto"].startswith("mailto:rh@beta.fr") and rows[1]["apply_page"] == "https://gamma.fr/carrieres"
    assert rows[1]["town"] == "DIJON"                       # Gamma's office in the departement, not Lyon


def test_a_small_field_is_completed_with_the_closest_jobs(base):
    from src.cv_pipeline.companies import CompanyRecommender
    graph = FakeGraph(known=SITES, related=[{"uri": "job:near", "title": "technicien", "jaccard": 0.3},
                               {"uri": "job:far", "title": "boulanger", "jaccard": 0.05}])
    out = CompanyRecommender(graph).catalogue({"uri": "job:chem", "title": "chimiste"}, "21", minimum=3, base=base)
    names = [r["name"] for r in out["companies"]]
    assert names[0] == "DELTA CHIMIE" and len(names) == 3   # chemistry first, then the nearby job's companies
    assert out["related_jobs"] == ["technicien"] and all(r["related"] for r in out["companies"][1:])
    enough = CompanyRecommender(graph).catalogue({"uri": "job:chem", "title": "chimiste"}, "21", minimum=1, base=base)
    assert enough["total"] == 1 and enough["related_jobs"] == []


def test_the_catalogue_pages(base):
    from src.cv_pipeline.companies import CompanyRecommender
    out = CompanyRecommender(FakeGraph(known=SITES)).catalogue({"uri": "job:dev", "title": "dev"}, None, page=2, per_page=2,
                                                     base=base)
    assert out["pages"] == 2 and len(out["companies"]) == 1


# ------------------------------------------------------ sectors the retriever suggests
class WordEncoder:
    """Texts -> vectors by the words they contain: enough to rank labels."""
    WORDS = ["mécanique", "machines", "ingénierie", "chimie", "cuisine"]

    def encode(self, texts, normalize_embeddings=True, convert_to_numpy=True, batch_size=64):
        import numpy as np
        out = []
        for text in texts:
            v = np.array([float(w in text.lower()) for w in self.WORDS]) + 1e-3
            out.append(v / np.linalg.norm(v))
        return np.array(out)


def test_the_retriever_suggests_the_closest_labels_only():
    from src.cv_pipeline.sector_suggest import suggest
    labels = [("25.62B", "Mécanique industrielle"), ("28.99B", "Fabrication de machines spécialisées"),
              ("71.12B", "Ingénierie, études techniques"), ("56.10A", "Restauration traditionnelle (cuisine)"),
              ("20.14Z", "Industrie de la chimie organique")]
    found = suggest("ingénieur mécanicien", "Conçoit des machines et systèmes de mécanique.", WordEncoder(), labels)
    assert [s["code"] for s in found] == ["25.62B", "28.99B"]                 # nothing about cooking or chemistry
    assert suggest("", "", WordEncoder(), labels) == [] and suggest("x", "", None, labels) == []


def test_suggested_sectors_bring_their_companies_with_a_label(base, monkeypatch):
    from src.cv_pipeline import sector_suggest
    from src.cv_pipeline.companies import CompanyRecommender

    class Graph(FakeGraph):
        def occupation_text(self, uri):
            return "développeur", ""

        def sectors_for(self, uri):
            return [{"code": "J62", "label": "Programmation", "naf": ["62.01Z", "62.02A"]}]

    monkeypatch.setattr(sector_suggest, "suggest",
                        lambda title, desc, encoder, labels=None: [{"code": "20.14Z", "label": "Chimie organique",
                                                                    "score": 0.4}])
    out = CompanyRecommender(Graph(known=SITES)).catalogue({"uri": "job:dev", "title": "dev"}, "21", base=base,
                                                encoder=WordEncoder())
    delta = next(r for r in out["companies"] if r["name"] == "DELTA CHIMIE")
    assert delta["suggested_sector"] == "Chimie organique" and not delta["related"]
    assert out["suggested_sectors"] == [{"code": "20.14Z", "label": "Chimie organique"}]
    assert all(r["suggested_sector"] is None for r in out["companies"] if r["name"] != "DELTA CHIMIE")


def test_filters_apply_to_the_whole_list_before_pages(base):
    from src.cv_pipeline.companies import CompanyRecommender
    graph = FakeGraph(known={**SITES, "222222222": {"email": "rh@beta.fr", "email_kind": "recrutement",
                                                    "website": "https://beta.fr", "source_page": "https://beta.fr/jobs"}})
    rec = CompanyRecommender(graph)
    out = rec.catalogue({"uri": "job:dev", "title": "dev"}, "21", per_page=1, level=2, base=base)
    assert out["total"] == 3 and out["shown"] == 2 and out["pages"] == 2 and out["levels"]["1"] == 1
    assert all(r["level"] == 2 for r in out["companies"])
    found = rec.catalogue({"uri": "job:dev", "title": "dev"}, "21", query="beaune", base=base)
    assert [r["name"] for r in found["companies"]] == ["BETA INFORMATIQUE"] and found["shown"] == 1


def test_a_company_known_only_from_the_register_is_never_listed(base):
    from src.cv_pipeline.companies import CompanyRecommender
    out = CompanyRecommender(FakeGraph()).catalogue({"uri": "job:dev", "title": "dev"}, "21", base=base)
    assert out["total"] == 0 and out["companies"] == []
