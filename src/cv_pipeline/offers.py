"""Internship offers published on the internet, from sources that allow it.

Two sources, which cover each other's gaps:

    company feeds   the companies already in the graph, read where they publish
                    their own offers: the public feed of the hiring software
                    their careers page links to (Greenhouse, Lever, Ashby,
                    Recruitee, SmartRecruiters), and the schema.org JobPosting
                    markup of their own pages. No account needed.
    France Travail  the official API (« Offres d'emploi v2 »), all of France.
                    Needs the student's own developer keys in .env
                    (FRANCE_TRAVAIL_CLIENT_ID / FRANCE_TRAVAIL_CLIENT_SECRET);
                    without them this source is simply skipped.

LinkedIn, Indeed and search engines are not sources: their terms forbid it.

Every offer, whatever its source, goes through the same two checks:
  * is it an internship or a work-study contract? -- its own words (stage,
    stagiaire, internship, alternance…) or the contract type the source gives;
  * is it in the student's field? -- its title is matched to an ESCO
    occupation by the same models as everything else, and kept when that
    occupation is the target, shares its ISCO group, or is one of its closest
    neighbours in the graph. The verdict and its reason travel with the offer.
"""
from __future__ import annotations

import html as html_lib
import json
import logging
import os
import re
import time
import unicodedata
from dataclasses import asdict, dataclass, field

USER_AGENT = ("PFE-Polytech-orientation/0.1 (projet etudiant, Polytech Dijon; "
              "lecture d'offres publiques)")

ATS = {
    "greenhouse": re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)", re.I),
    "lever": re.compile(r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9_.-]+)", re.I),
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)", re.I),
    "recruitee": re.compile(r"(?:https?://)([a-z0-9-]+)\.recruitee\.com", re.I),
    "smartrecruiters": re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)", re.I),
}
FEED_URL = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
    "recruitee": "https://{slug}.recruitee.com/api/offers/",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100",
}
NOT_A_SLUG = {"embed", "jobs", "job_board", "api", "v1", "careers", "www"}

INTERNSHIP = re.compile(r"(?i)(?<![\w-])(?:stages?(?!\s+manager)|stagiaires?|internships?|interns?|"
                        r"pfe|fin\s+d['’]\s*[ée]tudes|working\s+student|werkstudent)(?![\w-])")
BODY_INTERNSHIP = re.compile(r"(?i)(?<![\w-])(?:(?:un|en|ce|votre|du|de|notre)\s+stage(?:\s+de\s+fin)?(?![\w-])|"
                             r"stagiaires?|internships?|stage\s+de\s+\d+\s*mois)")
WORK_STUDY = re.compile(r"(?i)(?<![\w-])(?:alternances?|alternant(?:e|s)?|apprenti(?:e|s)?|apprentissage|"
                        r"contrat\s+(?:pro|de\s+professionnalisation)|work[-\s]study|apprentice(?:ship)?)(?![\w-])")
DURATION = re.compile(r"(?i)(\d+(?:\s*(?:à|-|to)\s*\d+)?)[-\s]*(mois|months?|semaines|weeks?)")
START = re.compile(r"(?i)(?:à\s+partir\s+(?:de|du|d['’])|dès|début|starting(?:\s+in)?|start\s+date\s*:?)\s+"
                   r"((?:janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|"
                   r"novembre|décembre|decembre|january|february|march|april|may|june|july|august|september|"
                   r"october|november|december)(?:\s+\d{4})?)")


@dataclass
class Offer:
    source: str              # "greenhouse", "jsonld", "france_travail"…
    source_id: str
    title: str
    company: str
    url: str
    city: str = ""
    postcode: str = ""
    published: str = ""
    description: str = ""
    contract: str = ""       # as the source labels it
    siren: str = ""          # when the company is one of the graph's
    kind: str = ""           # "stage" | "alternance" | "" (neither)
    duration: str = ""
    start: str = ""
    occupation_uri: str = ""
    occupation: str = ""
    relevance: str = ""      # "même métier" | "même famille" | "métier voisin" | ""
    reason: str = ""

    @property
    def departement(self) -> str:
        code = re.sub(r"\D", "", self.postcode)
        if len(code) < 2:
            return ""
        return code[:3] if code.startswith("97") else ("2A" if code[:3] in ("200", "201") else
                                                         "2B" if code[:3] in ("202", "206") else code[:2])

    def as_dict(self) -> dict:
        out = asdict(self)
        out["departement"] = self.departement
        out["description"] = self.description[:600]
        return out


# ------------------------------------------------------------------- helpers
def text_of(fragment: str) -> str:
    fragment = html_lib.unescape(fragment or "")
    fragment = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", fragment)
    fragment = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html_lib.unescape(fragment)).strip()


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def classify(offer: Offer) -> Offer:
    """Stage, alternance or neither -- from the offer's own words and contract."""
    head = f"{offer.title} {offer.contract}"
    body = offer.description[:3000]
    if INTERNSHIP.search(head) or re.search(r"(?i)\bintern\b|employmentType\W+INTERN", offer.contract):
        offer.kind = "stage"
    elif WORK_STUDY.search(head):
        offer.kind = "alternance"
    # in a description, « stage » alone is too loose -- English says « at every
    # stage of »; only phrasings that can only mean an internship count there
    elif BODY_INTERNSHIP.search(body[:400]) and not WORK_STUDY.search(body[:400]):
        offer.kind = "stage"
    elif WORK_STUDY.search(body[:400]):
        offer.kind = "alternance"
    text = f"{offer.title} {body}"
    if not offer.duration and (d := DURATION.search(text)):
        offer.duration = f"{d.group(1)} {d.group(2).lower()}"
    if not offer.start and (s := START.search(text)):
        offer.start = s.group(1)
    return offer


def dedupe(offers: list[Offer]) -> list[Offer]:
    """The same offer published in two places is shown once (the first source wins)."""
    seen, out = set(), []
    for offer in offers:
        key = (fold(offer.company)[:30], fold(offer.title)[:60], fold(offer.city)[:20])
        if key in seen:
            continue
        seen.add(key)
        out.append(offer)
    return out


# --------------------------------------------------------- company job feeds
def ats_links(page: str) -> dict:
    """{ats: slug} for every hiring software a page links to."""
    found = {}
    for name, pattern in ATS.items():
        for slug in pattern.findall(page or ""):
            slug = slug.strip("/").split("/")[0]
            if slug.lower() not in NOT_A_SLUG and name not in found:
                found[name] = slug
    return found


def parse_feed(ats: str, data, company: dict) -> list[Offer]:
    """Offers out of one hiring software's public JSON."""
    name, siren = company.get("name", ""), str(company.get("siren", ""))
    out = []
    if ats == "greenhouse":
        for job in (data or {}).get("jobs", []):
            out.append(Offer("greenhouse", str(job.get("id")), job.get("title", ""), name,
                             job.get("absolute_url", ""), city=(job.get("location") or {}).get("name", ""),
                             published=(job.get("updated_at") or "")[:10],
                             description=text_of(job.get("content", "")), siren=siren))
    elif ats == "lever":
        for job in data or []:
            cats = job.get("categories") or {}
            out.append(Offer("lever", job.get("id", ""), job.get("text", ""), name, job.get("hostedUrl", ""),
                             city=cats.get("location", ""), contract=cats.get("commitment", ""),
                             published=time.strftime("%Y-%m-%d", time.gmtime((job.get("createdAt") or 0) / 1000)),
                             description=job.get("descriptionPlain") or text_of(job.get("description", "")),
                             siren=siren))
    elif ats == "ashby":
        for job in (data or {}).get("jobs", []):
            out.append(Offer("ashby", job.get("id", ""), job.get("title", ""), name, job.get("jobUrl", ""),
                             city=job.get("location", ""), contract=job.get("employmentType", ""),
                             published=(job.get("publishedAt") or "")[:10],
                             description=job.get("descriptionPlain") or text_of(job.get("descriptionHtml", "")),
                             siren=siren))
    elif ats == "recruitee":
        for job in (data or {}).get("offers", []):
            out.append(Offer("recruitee", str(job.get("id")), job.get("title", ""), name,
                             job.get("careers_url", ""), city=job.get("city", ""),
                             postcode=job.get("postal_code") or "",
                             contract=job.get("employment_type_code", ""),
                             published=(job.get("published_at") or "")[:10],
                             description=text_of(job.get("description", "")), siren=siren))
    elif ats == "smartrecruiters":
        for job in (data or {}).get("content", []):
            location = job.get("location") or {}
            out.append(Offer("smartrecruiters", job.get("id", ""), job.get("name", ""), name,
                             f"https://jobs.smartrecruiters.com/{job.get('company', {}).get('identifier', '')}/{job.get('id', '')}",
                             city=location.get("city", ""), postcode=location.get("postalCode") or "",
                             contract=(job.get("typeOfEmployment") or {}).get("label", ""),
                             published=(job.get("releasedDate") or "")[:10], siren=siren))
    return out


def jsonld_offers(page: str, page_url: str, company: dict) -> list[Offer]:
    """schema.org JobPosting markup -- what search engines read to list job ads."""
    out = []
    for block in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page or ""):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for item in items:
            if not isinstance(item, dict) or "JobPosting" not in str(item.get("@type", "")):
                continue
            place = item.get("jobLocation") or {}
            place = place[0] if isinstance(place, list) and place else place
            address = (place or {}).get("address") or {} if isinstance(place, dict) else {}
            kind = item.get("employmentType", "")
            out.append(Offer("jsonld", str(item.get("identifier", {}).get("value", "") if isinstance(item.get("identifier"), dict) else item.get("identifier", "")) or item.get("title", ""),
                             item.get("title", ""), company.get("name", ""), item.get("url") or page_url,
                             city=address.get("addressLocality", "") if isinstance(address, dict) else "",
                             postcode=address.get("postalCode", "") if isinstance(address, dict) else "",
                             published=str(item.get("datePosted", ""))[:10],
                             description=text_of(item.get("description", "")),
                             contract=" ".join(kind) if isinstance(kind, list) else str(kind),
                             siren=str(company.get("siren", ""))))
    return out


def company_feeds(companies: list[dict], fetcher, client=None, progress=None) -> tuple[list[Offer], dict]:
    """Offers of the graph's companies: their hiring software's feed, and their own JobPosting markup."""
    import httpx
    from src.cv_pipeline.companies import CAREER_LINK
    owner = client or httpx.Client(timeout=12, headers={"User-Agent": USER_AGENT},
                                   follow_redirects=True)
    offers, stats = [], {"companies": len(companies), "with_feed": 0, "with_markup": 0, "feeds": {}}
    try:
        for done, company in enumerate(companies, 1):
            site = (company.get("website") or "").rstrip("/")
            if not site:
                continue
            home = fetcher.get(site) or ""
            pages = [(site, home)]
            for href in re.findall(r'href="([^"#]+)"', home)[:400]:
                if CAREER_LINK.search(href) and len(pages) < 3:
                    url = href if href.startswith("http") else site + "/" + href.lstrip("/")
                    if url.split("/")[2:3] == site.split("/")[2:3]:
                        pages.append((url, fetcher.get(url) or ""))
            links = {}
            for url, page in pages:
                links.update({k: v for k, v in ats_links(page).items() if k not in links})
                found = jsonld_offers(page, url, company)
                if found:
                    stats["with_markup"] += 1
                    offers += found
            for ats, slug in links.items():
                try:
                    response = owner.get(FEED_URL[ats].format(slug=slug))
                    if response.status_code == 200:
                        offers += parse_feed(ats, response.json(), company)
                        stats["with_feed"] += 1
                        stats["feeds"][ats] = stats["feeds"].get(ats, 0) + 1
                except (httpx.HTTPError, ValueError):
                    logging.info("feed %s/%s unreadable", ats, slug)
            if progress:
                progress(done, len(offers))
    finally:
        if client is None:
            owner.close()
    return offers, stats


# ------------------------------------------------------------- France Travail
FT_TOKEN = ("https://entreprise.francetravail.fr/connexion/oauth2/access_token"
            "?realm=%2Fpartenaire")
FT_SEARCH = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
FT_SCOPE = "api_offresdemploiv2 o2dsoffre"


def france_travail_ready() -> bool:
    return bool(os.environ.get("FRANCE_TRAVAIL_CLIENT_ID") and os.environ.get("FRANCE_TRAVAIL_CLIENT_SECRET"))


def parse_france_travail(data: dict) -> list[Offer]:
    out = []
    for item in (data or {}).get("resultats", []):
        place = item.get("lieuTravail") or {}
        origin = (item.get("origineOffre") or {}).get("urlOrigine") or \
            f"https://candidat.francetravail.fr/offres/recherche/detail/{item.get('id', '')}"
        city = re.sub(r"^\d+\s*-\s*", "", place.get("libelle", "")).title()
        contract = " ".join(filter(None, [item.get("typeContratLibelle", ""),
                                          item.get("natureContrat", ""),
                                          "alternance" if item.get("alternance") else ""]))
        out.append(Offer("france_travail", item.get("id", ""), item.get("intitule", ""),
                         (item.get("entreprise") or {}).get("nom", "") or "Entreprise non communiquée",
                         origin, city=city, postcode=place.get("codePostal", ""),
                         published=(item.get("dateCreation") or "")[:10],
                         description=item.get("description", ""), contract=contract))
    return out


def france_travail(keywords: str, departement: str | None = None, client=None,
                   pages: int = 3) -> list[Offer]:
    """Offers from the France Travail API for these keywords; [] without keys."""
    if not france_travail_ready():
        return []
    import httpx
    owner = client or httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT})
    try:
        token = owner.post(FT_TOKEN, data={
            "grant_type": "client_credentials", "scope": FT_SCOPE,
            "client_id": os.environ["FRANCE_TRAVAIL_CLIENT_ID"],
            "client_secret": os.environ["FRANCE_TRAVAIL_CLIENT_SECRET"]})
        token.raise_for_status()
        headers = {"Authorization": f"Bearer {token.json()['access_token']}", "Accept": "application/json"}
        out = []
        for page in range(pages):
            params = {"motsCles": keywords, "range": f"{page * 150}-{page * 150 + 149}"}
            if departement:
                params["departement"] = departement
            response = owner.get(FT_SEARCH, params=params, headers=headers)
            if response.status_code == 204:
                break
            response.raise_for_status()
            found = parse_france_travail(response.json())
            out += found
            if response.status_code != 206 or len(found) < 150:
                break
            time.sleep(0.15)                 # the API allows a few requests per second
        return out
    finally:
        if client is None:
            owner.close()


# ------------------------------------------------------------- relevance
@dataclass
class Target:
    uri: str
    title: str
    isco: str
    neighbours: set = field(default_factory=set)


def judge_relevance(offers: list[Offer], target: Target, matcher) -> list[Offer]:
    """Match each offer's title to an ESCO occupation; keep it when it is the
    student's, or close to it in ESCO (same ISCO group, or a graph neighbour)."""
    from src.cv_pipeline.match import clean_title
    if not offers:
        return []
    titles = [clean_title(o.title) or o.title for o in offers]
    results = matcher.match(titles, top_n=1, context="none")
    for offer, result in zip(offers, results):
        top = result.matches[0]
        offer.occupation_uri, offer.occupation = top.uri, top.display_title
        if top.uri == target.uri:
            offer.relevance, offer.reason = "même métier", f"« {offer.title} » est un poste de {top.display_title}"
        elif top.uri in target.neighbours:
            offer.relevance, offer.reason = "métier voisin", (f"{top.display_title} partage beaucoup de "
                                                              f"compétences avec {target.title}")
        elif top.isco_group and top.isco_group[:4] == target.isco[:4]:
            offer.relevance, offer.reason = "même famille", (f"{top.display_title} est dans la même famille "
                                                             f"ISCO ({target.isco[:4]}) que {target.title}")
    return offers
