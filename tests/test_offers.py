"""Internship offers: feeds read, France Travail read, every offer judged the same way."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline import offers as of  # noqa: E402
from src.cv_pipeline.offers import (  # noqa: E402
    Offer, Target, ats_links, classify, dedupe, judge_relevance, jsonld_offers,
    parse_feed, parse_france_travail,
)

COMPANY = {"siren": "123456789", "name": "ACME", "website": "https://acme.fr"}


def test_hiring_software_is_found_in_a_careers_page():
    page = ('<a href="https://boards.greenhouse.io/acmeenergy">Offres</a>'
            '<a href="https://jobs.lever.co/acme/123">x</a>'
            '<iframe src="https://acme-jobs.recruitee.com/o/stage"></iframe>'
            '<a href="https://jobs.ashbyhq.com/acme">y</a>'
            '<a href="https://careers.smartrecruiters.com/AcmeSA">z</a>')
    assert ats_links(page) == {"greenhouse": "acmeenergy", "lever": "acme", "recruitee": "acme-jobs",
                               "ashby": "acme", "smartrecruiters": "AcmeSA"}
    assert ats_links("<a href='https://boards.greenhouse.io/embed/job_board'>") == {}


def test_each_feed_format_is_read():
    greenhouse = parse_feed("greenhouse", {"jobs": [{"id": 1, "title": "Stage - Ingénieur énergie",
        "absolute_url": "https://x/1", "location": {"name": "Dijon"}, "updated_at": "2026-11-20T10:00:00Z",
        "content": "&lt;p&gt;Stage de 6 mois&lt;/p&gt;"}]}, COMPANY)
    assert greenhouse[0].title == "Stage - Ingénieur énergie" and greenhouse[0].description == "Stage de 6 mois"
    assert greenhouse[0].siren == "123456789" and greenhouse[0].published == "2026-11-20"
    lever = parse_feed("lever", [{"id": "a", "text": "Data intern", "hostedUrl": "https://l/a",
                                  "categories": {"location": "Paris", "commitment": "Internship"},
                                  "createdAt": 1795000000000, "descriptionPlain": "6 months"}], COMPANY)
    assert lever[0].contract == "Internship" and lever[0].city == "Paris"
    recruitee = parse_feed("recruitee", {"offers": [{"id": 7, "title": "Alternance commercial",
        "careers_url": "https://r/7", "city": "Lyon", "postal_code": "69003"}]}, COMPANY)
    assert recruitee[0].departement == "69"
    assert parse_feed("greenhouse", None, COMPANY) == []


def test_jobposting_markup_is_read():
    page = """<script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting",
      "title":"Stagiaire ingénieur thermique","datePosted":"2026-11-02","employmentType":"INTERN",
      "description":"<p>Stage de fin d'études de 6 mois à partir de février 2027</p>",
      "jobLocation":{"@type":"Place","address":{"addressLocality":"Dijon","postalCode":"21000"}}}</script>"""
    found = jsonld_offers(page, "https://acme.fr/carrieres", COMPANY)
    assert len(found) == 1
    offer = classify(found[0])
    assert offer.kind == "stage" and offer.city == "Dijon" and offer.departement == "21"
    assert offer.duration == "6 mois" and offer.start == "février 2027"
    assert jsonld_offers("<script type='application/ld+json'>{broken</script>", "u", COMPANY) == []


def test_france_travail_results_are_read():
    data = {"resultats": [{"id": "193ABC", "intitule": "Stagiaire en efficacité énergétique (H/F)",
        "description": "Stage de 6 mois", "dateCreation": "2026-11-18T09:00:00.000Z",
        "lieuTravail": {"libelle": "21 - DIJON", "codePostal": "21000"},
        "entreprise": {"nom": "ENERGIA"}, "typeContratLibelle": "Contrat à durée déterminée",
        "origineOffre": {"urlOrigine": "https://candidat.francetravail.fr/offres/recherche/detail/193ABC"}},
        {"id": "2", "intitule": "Apprenti électricien", "lieuTravail": {"libelle": "75 - PARIS 10"},
         "alternance": True}]}
    first, second = parse_france_travail(data)
    assert first.company == "ENERGIA" and first.city == "Dijon" and first.departement == "21"
    assert classify(first).kind == "stage"
    assert classify(second).kind == "alternance" and second.company == "Entreprise non communiquée"
    assert second.url.endswith("/detail/2")


def test_france_travail_is_skipped_without_keys(monkeypatch):
    monkeypatch.delenv("FRANCE_TRAVAIL_CLIENT_ID", raising=False)
    monkeypatch.delenv("FRANCE_TRAVAIL_CLIENT_SECRET", raising=False)
    assert of.france_travail("stage énergie") == []


def test_france_travail_authenticates_then_pages(monkeypatch):
    monkeypatch.setenv("FRANCE_TRAVAIL_CLIENT_ID", "id")
    monkeypatch.setenv("FRANCE_TRAVAIL_CLIENT_SECRET", "secret")
    calls = []

    class Response:
        def __init__(self, status, body):
            self.status_code, self._body = status, body

        def json(self):
            return self._body

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

    class Client:
        def post(self, url, data):
            calls.append(("token", data["grant_type"], data["scope"]))
            return Response(200, {"access_token": "T"})

        def get(self, url, params, headers):
            calls.append(("search", params["motsCles"], params.get("departement"), headers["Authorization"]))
            return Response(200, {"resultats": [{"id": "1", "intitule": "Stage énergie"}]})

    found = of.france_travail("stage énergie", "21", client=Client())
    assert [o.title for o in found] == ["Stage énergie"]
    assert calls[0] == ("token", "client_credentials", of.FT_SCOPE)
    assert calls[1] == ("search", "stage énergie", "21", "Bearer T")


def test_internship_and_work_study_are_told_apart_and_jobs_are_not_either():
    assert classify(Offer("x", "1", "Stage - Data analyst", "A", "u")).kind == "stage"
    assert classify(Offer("x", "2", "Data Science Intern", "A", "u")).kind == "stage"
    assert classify(Offer("x", "3", "Alternant développeur", "A", "u")).kind == "alternance"
    assert classify(Offer("x", "4", "Ingénieur énergie confirmé", "A", "u", description="CDI, 5 ans d'expérience")).kind == ""
    assert classify(Offer("x", "5", "Stage manager", "A", "u")).kind == ""


def test_the_same_offer_from_two_sources_is_shown_once():
    a = Offer("greenhouse", "1", "Stage ingénieur énergie", "ACME", "u1", city="Dijon")
    b = Offer("france_travail", "9", "Stage Ingénieur Énergie", "Acme", "u2", city="DIJON")
    c = Offer("france_travail", "8", "Stage ingénieur énergie", "Acme", "u3", city="Lyon")
    assert dedupe([a, b, c]) == [a, c]


def test_relevance_comes_from_the_esco_occupation_of_the_title():
    def match(uri, title, isco):
        return SimpleNamespace(uri=uri, display_title=title, isco_group=isco)

    table = {"ingénieur énergie": match("energy", "ingénieur en énergie", "2149"),
             "technicien thermique": match("heat", "technicien chauffagiste", "7126"),
             "ingénieur procédés": match("process", "ingénieur procédés énergie", "2149"),
             "data analyst": match("data", "analyste de données", "2511")}

    class Matcher:
        def match(self, titles, top_n, context):
            assert context == "none"           # offers are not each other's career history
            return [SimpleNamespace(matches=[table[t]]) for t in titles]

    offers = [Offer("x", str(i), f"Stage {t}", "A", "u") for i, t in enumerate(table)]
    judged = judge_relevance(offers, Target("energy", "ingénieur en énergie", "2149", {"heat"}), Matcher())
    assert [o.relevance for o in judged] == ["même métier", "métier voisin", "même famille", ""]
    assert "ingénieur en énergie" in judged[0].reason


def test_an_english_description_saying_stage_is_not_an_internship():
    job = Offer("greenhouse", "1", "Director, Technical Program Management", "A", "u",
                description="You will lead programs at every stage of the product lifecycle.")
    assert classify(job).kind == ""
    assert classify(Offer("x", "2", "Ingénieur énergie", "A", "u",
                          description="Nous proposons un stage de 6 mois.")).kind == "stage"
