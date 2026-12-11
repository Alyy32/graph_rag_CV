"""Objective 4: finding companies and the address to apply to, offline.

No network, no Neo4j. Pages are served from a dict, the company search from a
list, so what is tested is the logic that decides what a student is shown --
above all that an address is only ever one the company published itself.
"""
from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline import companies as co  # noqa: E402
from src.cv_pipeline.companies import (  # noqa: E402
    HEADCOUNT, CompanyFinder, CompanyLead, Ledger, classify, departement_of, domain_candidates,
    display_name, emails_in, find_contact, location_of, mailto, nace_prefix, official_page, same_organisation,
)


# ------------------------------------------------------------- addresses
def test_obfuscated_and_plain_addresses_are_read():
    html = ('<a href="mailto:recrutement@acme.fr">écrire</a> '
            'ou rh [at] acme [dot] fr, ou logo@2x.png')
    assert emails_in(html) == {"recrutement@acme.fr", "rh@acme.fr"}


def test_only_the_companys_own_domain_counts():
    assert same_organisation("rh@acme.fr", "acme.fr")
    assert same_organisation("jobs@careers.acme.fr", "www.acme.fr")
    assert not same_organisation("contact@agence-web.fr", "acme.fr")
    assert not same_organisation("acme@gmail.com", "acme.fr")


@pytest.mark.parametrize("email,page,expected", [
    ("recrutement@acme.fr", "https://acme.fr/contact", 3),
    ("rh@acme.fr", "https://acme.fr/", 3),
    ("jobs@acme.fr", "https://acme.fr/", 3),
    ("marie.dupont@acme.fr", "https://acme.fr/carrieres", 2),   # published to recruit
    ("marie.dupont@acme.fr", "https://acme.fr/equipe", 0),      # published, not to recruit
    ("contact@acme.fr", "https://acme.fr/contact", 1),
    ("noreply@acme.fr", "https://acme.fr/recrutement", 0),
    ("dpo@acme.fr", "https://acme.fr/mentions-legales", 0),
    ("commercial@acme.fr", "https://acme.fr/contact", 0),
])
def test_address_ranking(email, page, expected):
    assert classify(email, page) == expected


def test_a_named_address_on_a_page_that_talks_about_recruiting_is_kept():
    assert classify("paul.martin@acme.fr", "https://acme.fr/equipe",
                    "Envoyez votre candidature à Paul") == 2


# ------------------------------------------------------------- codes and places
def test_nace_prefix_matches_naf_2025_numbering():
    assert nace_prefix("K62.1") == "62.1"
    assert nace_prefix("R86.94") == "86.94"
    assert nace_prefix("K62") == "62."


@pytest.mark.parametrize("postcode,dep", [
    ("21000", "21"), ("75008", "75"), ("20090", "2A"), ("20200", "2B"),
    ("97400", "974"), ("", ""), ("ABCDE", "")])
def test_departement_of(postcode, dep):
    assert departement_of(postcode) == dep


def test_the_office_in_the_requested_departement_wins_over_headquarters():
    """The real bug: a Strasbourg company with a Dijon office matched dep. 21,
    was stored at its Strasbourg HQ, and the graph filter then dropped it."""
    company = {"siege": {"code_postal": "67000", "libelle_commune": "STRASBOURG"},
               "matching_etablissements": [
                   {"code_postal": "69003", "libelle_commune": "LYON"},
                   {"code_postal": "21000", "libelle_commune": "DIJON",
                    "adresse": "12 RUE DE LA LIBERTE 21000 DIJON "}]}
    assert location_of(company, "21") == ("DIJON", "21", "12 RUE DE LA LIBERTE 21000 DIJON")
    assert location_of({"siege": company["siege"]}, "21") == ("STRASBOURG", "67", "")


def test_headcount_codes_read_as_words_and_the_official_page_is_the_public_register():
    assert HEADCOUNT["12"] == "20 à 49 salariés"
    assert HEADCOUNT.get("NN") is None                # unknown size: show nothing
    assert official_page("123456789") == "https://annuaire-entreprises.data.gouv.fr/entreprise/123456789"


def test_domain_guesses_drop_legal_words():
    guesses, needle = domain_candidates("ACME CONSEIL SAS")
    assert guesses[:2] == ["acmeconseil.fr", "acmeconseil.com"]
    assert "acme-conseil.fr" in guesses
    assert needle == "acmeconseil"
    assert domain_candidates("SA") == ([], "")


# ------------------------------------------------------------- one company
class PageFetcher:
    """Fetcher stand-in: serves pages from a dict, records what was asked."""

    def __init__(self, pages):
        self.pages = pages
        self.asked = []

    def get(self, url):
        self.asked.append(url)
        return self.pages.get(url.rstrip("/")) or self.pages.get(url)

    def clear(self):
        pass


def company(name="ACME", siren="123456789", naf="62.01Z", postcode="21000"):
    return {"nom_complet": name, "siren": siren, "activite_principale": naf,
            "siege": {"code_postal": postcode, "libelle_commune": "DIJON"}}


@pytest.fixture(autouse=True)
def every_domain_resolves(monkeypatch):
    monkeypatch.setattr(co, "resolves", lambda domain: True)


def test_find_contact_prefers_the_recruitment_address_and_checks_the_siren():
    fetcher = PageFetcher({
        "https://acme.fr": "<h1>Acme</h1> contact@acme.fr",
        "https://acme.fr/recrutement": "Postulez : recrutement@acme.fr",
        "https://acme.fr/mentions-legales": "ACME SAS, RCS Dijon 123 456 789",
    })
    lead = find_contact(company(), fetcher, "21")
    assert lead.email == "recrutement@acme.fr"
    assert lead.email_kind == "recrutement"
    assert lead.source_page == "https://acme.fr/recrutement"
    assert lead.siren_on_site is True
    assert (lead.city, lead.departement) == ("DIJON", "21")


def test_a_namesake_site_with_neither_siren_nor_address_is_refused():
    """The real case: andre.fr names 'ANDRE', a Beaune accounting firm, and is a
    shoe brand. A student would have applied to the wrong company."""
    fetcher = PageFetcher({"https://andre.fr": "André, chaussures femme. contact@andre.fr"})
    assert find_contact(company("ANDRE", postcode="21200"), fetcher, "21") is None


def test_the_company_postcode_or_town_on_its_site_is_enough_proof():
    shown_postcode = PageFetcher({"https://acme.fr": "Acme, 3 rue X, 21000. contact@acme.fr"})
    shown_town = PageFetcher({"https://acme.fr": "Acme, en plein cœur de Dijon. contact@acme.fr"})
    a_longer_number = PageFetcher({"https://acme.fr": "Acme, appelez le 0321000999. contact@acme.fr"})
    assert find_contact(company(), shown_postcode, "21").siren_on_site is False
    assert find_contact(company(), shown_town, "21") is not None
    assert find_contact(company(), a_longer_number, "21") is None


def test_register_noise_is_dropped_from_display_names():
    assert display_name("ANDRE LE GROUPE (VOIR OBS) (A.L.G.)") == "ANDRE LE GROUPE"
    assert display_name("EURL L'ESSENTIEL (EURL L'ESSENTIEL) (EURL L'ESSENTIEL)") == "EURL L'ESSENTIEL"
    assert display_name("QINTENS (QINTENS) (FIDUCIAIRE LYONNAISE)") == "QINTENS (FIDUCIAIRE LYONNAISE)"
    assert display_name("GROUPE X (LOGISTIQUE)") == "GROUPE X (LOGISTIQUE)"


def test_a_homepage_that_does_not_name_the_company_is_not_its_site():
    fetcher = PageFetcher({"https://acme.fr": "Ce domaine est à vendre",
                           "https://acme.com": "Welcome to something else"})
    assert find_contact(company(), fetcher) is None


def test_an_address_on_another_domain_is_never_used():
    fetcher = PageFetcher({"https://acme.fr": "Acme. Site réalisé par hello@agence-web.fr"})
    assert find_contact(company(), fetcher) is None


def test_no_published_address_means_no_lead():
    fetcher = PageFetcher({"https://acme.fr": "Acme, formulaire de contact uniquement"})
    assert find_contact(company(), fetcher) is None


# ------------------------------------------------------------- batches
def test_collect_remembers_every_company_tried_and_resumes(tmp_path):
    pages = {f"https://firm{i}.fr": f"Firm{i} contact@firm{i}.fr, 21000 Dijon" for i in range(0, 30, 2)}
    results = [company(name=f"FIRM{i}", siren=str(100000000 + i)) for i in range(30)]

    def search(codes, departement, page):
        start = (page - 1) * 10
        return results[start:start + 10], 3

    ledger = Ledger(tmp_path / "ledger.json")
    finder = CompanyFinder(fetcher=PageFetcher(pages), ledger=ledger, search=search)
    first = finder.collect(["62.01Z"], "21", needed=5)
    assert len(first["leads"]) >= 5
    tried_once = set(ledger.tried)
    assert len(tried_once) == first["tried"]

    # a second batch never re-examines a company, found or not
    second = CompanyFinder(fetcher=PageFetcher(pages), ledger=Ledger(tmp_path / "ledger.json"),
                           search=search).collect(["62.01Z"], "21", needed=5)
    assert not ({lead.siren for lead in second["leads"]} & tried_once)


def test_the_ledger_survives_the_page_cache_being_cleared(tmp_path):
    ledger = Ledger(tmp_path / "ledger.json")
    ledger.shown["123"] = "https://acme.fr"
    ledger.tried.add("123")
    ledger.save()
    reread = Ledger(tmp_path / "ledger.json")
    assert reread.shown == {"123": "https://acme.fr"} and "123" in reread.tried
    reread.reset()
    assert Ledger(tmp_path / "ledger.json").shown == {}


# ------------------------------------------------------------- the button
def test_mailto_prefills_subject_and_letter_for_the_published_address():
    lead = CompanyLead(siren="1", name="ACME", city="DIJON", naf="62.01Z", sector="",
                       website="https://acme.fr", email="recrutement@acme.fr",
                       email_kind="recrutement", source_page="https://acme.fr/recrutement")
    for value in (lead, lead.as_dict()):
        link = mailto(value, "data scientist")
        parsed = urlparse(link)
        assert parsed.scheme == "mailto" and parsed.path == "recrutement@acme.fr"
        query = parse_qs(parsed.query)
        assert query["subject"] == ["Candidature spontanée — data scientist"]
        assert "ACME" in query["body"][0] and "data scientist" in query["body"][0]


# ------------------------------------------------------------- the HTTP limits
def mock_fetcher(tmp_path, handler):
    import httpx
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    return co.Fetcher(cache_dir=tmp_path / "cache", client=client)


def test_a_huge_page_is_cut_at_the_size_ceiling(tmp_path, monkeypatch):
    import httpx
    monkeypatch.setattr(co, "PAGE_BYTES", 10_000)
    big = b"<html>" + b"a" * 200_000
    fetcher = mock_fetcher(tmp_path, lambda request: httpx.Response(
        200, headers={"content-type": "text/html"}, content=big))
    text = fetcher._raw("https://acme.fr/")
    assert text is not None and len(text) < 200_000


def test_non_html_and_errors_are_not_pages(tmp_path):
    import httpx

    def handler(request):
        if request.url.path == "/cv.pdf":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")
        return httpx.Response(404)
    fetcher = mock_fetcher(tmp_path, handler)
    assert fetcher._raw("https://acme.fr/cv.pdf") is None
    assert fetcher._raw("https://acme.fr/absent") is None


def test_robots_txt_is_honoured(tmp_path):
    import httpx

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, headers={"content-type": "text/plain"},
                                  content=b"User-agent: *\nDisallow: /recrutement\n")
        return httpx.Response(200, headers={"content-type": "text/html"},
                              content=b"<html>rh@acme.fr</html>")
    fetcher = mock_fetcher(tmp_path, handler)
    assert fetcher.get("https://acme.fr/recrutement") is None
    assert "rh@acme.fr" in fetcher.get("https://acme.fr/contact")


def test_clearing_the_page_cache_keeps_nothing(tmp_path):
    import httpx
    fetcher = mock_fetcher(tmp_path, lambda r: httpx.Response(
        200, headers={"content-type": "text/html"}, content=b"<html>x</html>"))
    fetcher.get("https://acme.fr/")
    assert any((tmp_path / "cache").rglob("*.html"))
    fetcher.clear()
    assert not (tmp_path / "cache").exists()


@pytest.mark.parametrize("raw,shown", [
    ("ACADIR (ACADIR)", "ACADIR"),
    ("TIBCO (TIBCO)", "TIBCO"),
    ("SOCIETE GENERALE DE TRANSPORT (SGT)", "SOCIETE GENERALE DE TRANSPORT (SGT)"),
    ("GROUPE X (LOGISTIQUE)", "GROUPE X (LOGISTIQUE)"),
    ("EQUASENS", "EQUASENS")])
def test_display_name_drops_only_a_repeated_acronym(raw, shown):
    from src.cv_pipeline.companies import display_name
    assert display_name(raw) == shown


def test_one_stalled_site_does_not_hold_the_batch(tmp_path, monkeypatch):
    """The live-run bug: a page of 25 results waited for its slowest site."""
    import threading
    import time as clock
    monkeypatch.setattr(co, "RESULTS_PAGE_SECONDS", 0.5)
    release = threading.Event()

    class SlowFetcher(PageFetcher):
        def get(self, url):
            if "slow" in url:
                release.wait(5)              # stands in for a site that never answers
            return super().get(url)

    pages = {f"https://fast{i}.fr": f"Fast{i} contact@fast{i}.fr, 21000 Dijon" for i in range(3)}
    results = [company(name="SLOW", siren="999999999")] + \
              [company(name=f"FAST{i}", siren=str(100000000 + i)) for i in range(3)]
    finder = CompanyFinder(fetcher=SlowFetcher(pages), ledger=Ledger(tmp_path / "l.json"),
                           search=lambda codes, dep, page: (results, 1))
    started = clock.monotonic()
    result = finder.collect(["62.01Z"], needed=10)
    elapsed = clock.monotonic() - started
    release.set()
    assert elapsed < 3, f"waited {elapsed:.1f}s for a stalled site"
    assert {lead.siren for lead in result["leads"]} == {"100000000", "100000001", "100000002"}
    assert "999999999" in finder.ledger.tried     # dropped, and not retried next time


# ------------------------------------------- trade names, Wikidata, abroad, added
def test_a_trade_name_gives_the_site_the_legal_name_misses():
    from src.cv_pipeline.companies import guesses_for, names_of
    firm = {**company("SOCIETE INFORMATIQUE DU CENTRE"), "sigle": "SIC",
            "siege": {"code_postal": "21000", "libelle_commune": "DIJON", "liste_enseignes": ["CODELAB"]}}
    assert names_of(firm) == ["SOCIETE INFORMATIQUE DU CENTRE", "SIC", "CODELAB"]
    assert ("codelab.fr", "codelab") in guesses_for(firm)
    fetcher = PageFetcher({"https://codelab.fr": "CodeLab, 21000 Dijon — jobs@codelab.fr"})
    assert find_contact(firm, fetcher, "21").website == "https://codelab.fr"


def test_a_site_known_to_be_the_companys_is_used_without_guessing():
    firm = {**company("NOM SANS RAPPORT"), "_website": "https://www.marque.fr"}
    fetcher = PageFetcher({"https://www.marque.fr": "Marque — RCS 123 456 789 — recrutement@marque.fr"})
    lead = find_contact(firm, fetcher, "21")
    assert lead.email == "recrutement@marque.fr" and lead.siren_on_site
    assert fetcher.asked[0] == "https://www.marque.fr/"


def test_a_company_abroad_keeps_its_country_and_needs_no_french_proof():
    firm = {"siren": "wd:Q42", "nom_complet": "Beispiel GmbH", "_website": "https://beispiel.de", "_trusted": True,
            "_country": "DE", "_city": "Berlin", "activite_principale": "62.01Z"}
    lead = find_contact(firm, PageFetcher({"https://beispiel.de": "Karriere: jobs@beispiel.de"}))
    assert (lead.country, lead.departement, lead.city, lead.origin) == ("DE", "DE", "Berlin", "wikidata")
    assert official_page("wd:Q42") == "https://www.wikidata.org/wiki/Q42" and official_page("web:x.de") == ""


def test_wikidata_companies_abroad_are_matched_to_the_students_naf_codes():
    from src.cv_pipeline import wikidata
    asked = []

    def run(sparql):
        asked.append(sparql)
        return [{"c": "http://www.wikidata.org/entity/Q7", "i": "http://www.wikidata.org/entity/Q100",
                 "s": "https://beispiel.de/", "n": "Beispiel", "t": "Berlin"}]
    found = wikidata.companies_abroad(["62.01Z", "62.02A"], "DE", run=run,
                                      known={"Q100": "62.01", "Q200": "62", "Q300": "10.1"})
    assert found[0]["activite_principale"] == "62.01Z" and found[0]["_website"] == "https://beispiel.de"
    assert "wd:Q100" in asked[0] and "wd:Q200" not in asked[0] and "wd:Q183" in asked[0]
    assert wikidata.official_sites(["123"], run=run) == {}        # not a SIREN: nothing asked


def test_collect_abroad_reads_wikidata_and_stops_when_it_is_down(tmp_path):
    def abroad(codes, country, offset, limit):
        if offset:
            return []
        return [{"siren": "wd:Q1", "nom_complet": "Alpha", "_website": "https://alpha.de", "_trusted": True,
                 "_country": country, "_city": "Köln", "activite_principale": codes[0]}]
    finder = CompanyFinder(fetcher=PageFetcher({"https://alpha.de": "jobs@alpha.de"}), ledger=Ledger(tmp_path / "l.json"),
                           search=None, sites=lambda s: {}, abroad=abroad)
    out = finder.collect(["62.01Z"], "DE", needed=5)
    assert [lead.siren for lead in out["leads"]] == ["wd:Q1"] and out["exhausted"]

    def down(*args, **kwargs):
        raise RuntimeError("429")
    out = CompanyFinder(fetcher=PageFetcher({}), ledger=Ledger(tmp_path / "m.json"), search=None,
                        sites=lambda s: {}, abroad=down).collect(["62.01Z"], "BE")
    assert out["leads"] == [] and out["exhausted"]


def test_a_student_adds_a_company_checked_against_the_register():
    from src.cv_pipeline.companies import add_company, site_of
    assert site_of("www.Acme.fr/contact") == "https://acme.fr" and site_of("linkedin.com/company/x") == ""
    pages = {"https://acme.fr": "ACME SAS, RCS 123 456 789 — rh@acme.fr"}
    lead, why = add_company("acme.fr", fetcher=PageFetcher(pages), search=lambda q: [company("ACME")])
    assert why == "" and lead.origin == "etudiant" and lead.siren == "123456789"
    lead, why = add_company("acme.fr", fetcher=PageFetcher({"https://acme.fr": "Acme — rh@acme.fr"}),
                            search=lambda q: [company("ACME", postcode="75001")])
    assert lead is None and "SIREN" in why                       # no proof it is this company
    lead, why = add_company("firma.de", "Firma", "DE", "62.01Z", PageFetcher({"https://firma.de": "jobs@firma.de"}))
    assert lead.country == "DE" and lead.naf == "62.01Z" and lead.siren == "web:firma.de"


def test_the_siren_on_a_legal_notice_linked_from_the_footer_is_proof():
    fetcher = PageFetcher({
        "https://acme.fr": 'Acme — rh@acme.fr <footer><a href="/fr/informations-legales.html">Infos</a></footer>',
        "https://acme.fr/fr/informations-legales.html": "ACME SAS — SIREN 123 456 789"})
    lead = find_contact(company(postcode="75001"), fetcher)
    assert lead and lead.siren_on_site and lead.email == "rh@acme.fr"


def test_the_trace_says_why_nothing_was_kept():
    trace = {}
    assert find_contact(company(postcode="75001"), PageFetcher({"https://acme.fr": "Acme — rh@acme.fr"}),
                        trace=trace) is None
    assert trace["why"] == "no_proof"
    trace = {}
    assert find_contact(company(), PageFetcher({}), trace=trace) is None and trace["why"] == "no_site"
