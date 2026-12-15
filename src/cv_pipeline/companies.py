"""Companies in the student's field, with the address to send a spontaneous application to.

Objective 4 of the project. A student names a target job; the platform returns
20 companies working in that field, each with the recruitment address the company
publishes on its own website, behind a "Candidature spontanée" button that opens
the student's mail app. When the student has gone through the 20, the next batch
is built and the page cache of the previous one is dropped.

The chain is explainable end to end, which the subject requires:

    target job --(retriever)--> ESCO occupation
               --(ESCO-NACE rev 2.1 crosswalk, European Commission)--> sectors
               --(INSEE table NAF 2025 -> NAF rev 2)--> activity codes
               --(recherche-entreprises.api.gouv.fr)--> active companies
               --(the company's own website)--> published recruitment address

The last two hops are where a crawler can go wrong, so they are deliberately
narrow:

  * No LinkedIn, no Indeed, nothing behind a login or an anti-bot wall. Only
    the company's own site, robots.txt honoured, five requests at a time.
  * An address is used only if the company published it on its own domain.
    Nothing is guessed: no prenom.nom@ patterns, which would be personal data
    the person never chose to publish. A named person's address is kept only
    when it appears on a recruitment page -- published for exactly this use.
  * Every address carries the page it was found on, so the student can check.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import unicodedata
import urllib.parse
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CROSSWALK = ROOT / "data" / "external" / "esco_nace" / "ESCO-NACE_rev2.1_crosswalk.xlsx"
NAF_TABLE = ROOT / "data" / "external" / "naf" / "Correspondances_inversees_NAF2025-NAFrev2.xlsx"
SECTOR_CACHE = ROOT / "models" / ".cache" / "occupation_naf.json"
STATE_DIR = ROOT / "data" / "platform"
LEDGER = STATE_DIR / "companies_tried.json"
PAGE_CACHE = STATE_DIR / "page_cache"

API = "https://recherche-entreprises.api.gouv.fr/search"
USER_AGENT = ("PFE-Polytech-orientation/0.1 (projet etudiant, Polytech Dijon; "
              "respecte robots.txt)")
BATCH_SIZE = 20
MAX_TRIED = 120            # companies examined per batch before giving up
CONCURRENCY = 5
TIMEOUT = 6.0
PAGE_SECONDS = 12.0        # hard ceiling per page, however slowly the server sends
PAGE_BYTES = 1_500_000
COMPANY_SECONDS = 45.0     # give up on one company's site after this
DNS_SECONDS = 3.0
# A page of 25 search results never waits longer than this for its slowest
# company. In the first live runs one stalled site held a whole page -- and the
# student watching the progress line -- for minutes.
RESULTS_PAGE_SECONDS = 75.0
# at least 6 employees: a company that size has someone to read the application
TRANCHES = "03,11,12,21,22,31,32,41,42,51,52,53"

PAGES = ["", "/contact", "/nous-contacter", "/recrutement", "/carrieres",
         "/careers", "/nous-rejoindre", "/rejoignez-nous", "/emploi", "/jobs",
         "/mentions-legales"]
CAREER_LINK = re.compile(r"recrut|carri[eè]re|career|rejoindre|rejoignez|join|"
                         r"emploi|jobs?\b|talent|candidat|stage", re.I)
# the legal notice, where French sites must print their SIREN (loi pour la confiance
# dans l'économie numérique) -- linked from the footer under many names
LEGAL_LINK = re.compile(r"mentions?[-_ ]?l[eé]gales?|legal|cgu|conditions[-_]g[eé]n[eé]rales|"
                        r"informations[-_]l[eé]gales|impressum|a[-_]propos|qui[-_]sommes", re.I)
CAREER_PAGE = re.compile(r"recrut|carri[eè]re|career|rejoindre|rejoignez|join|"
                         r"emploi|jobs?|talent|candidat", re.I)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}")
OBFUSCATED = re.compile(
    r"([A-Za-z0-9._%+-]{1,64})\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\[\s*@\s*\]|"
    r"\(\s*@\s*\)|\[\s*arobase\s*\]|\(\s*arobase\s*\))\s*"
    r"([A-Za-z0-9-]+(?:\s*(?:\.|\[\s*dot\s*\]|\(\s*dot\s*\)|\[\s*point\s*\]|"
    r"\(\s*point\s*\))\s*[A-Za-z0-9-]+)+)", re.I)
REJECT_LOCAL = re.compile(
    r"no-?reply|ne-?pas-?repondre|dpo|rgpd|gdpr|privacy|donnees|presse|press|"
    r"media|compta|factur|invoice|billing|support|sav\b|webmaster|abuse|"
    r"unsubscribe|newsletter|marketing|commercial|sales|ventes?|achats?|devis", re.I)
RECRUIT_LOCAL = re.compile(r"recrut|\brh\b|^rh|^hr\b|^hr[.-]|drh|jobs?|career|carriere|"
                           r"talent|candidat|emploi|stage|join|rejoindre|people", re.I)
GENERIC_LOCAL = re.compile(r"^(contact|info|infos|hello|bonjour|accueil|direction|"
                           r"admin|office|secretariat|agence)\b", re.I)
NOMINATIVE_LOCAL = re.compile(r"^[a-z]{2,}[._-][a-z]{2,}$", re.I)
LEGAL_WORDS = re.compile(r"\b(sas|sasu|sarl|eurl|sa|sca|snc|selarl|sci|groupe|group|"
                         r"france|holding|societe|soc|et|de|des|du|la|le|les|l|d)\b")
PARKED = re.compile(r"domain (is )?for sale|domaine (est )?[àa] vendre|parked|"
                    r"buy this domain|godaddy|sedo", re.I)


# ------------------------------------------------------------------ sectors
@dataclass
class Sector:
    nace: str          # NACE rev 2.1, as the crosswalk writes it: "K62.1"
    label: str         # French title of that NACE code
    naf_rev2: list     # the codes recherche-entreprises can filter on


CROSSWALK_URL = ("https://esco.ec.europa.eu/system/files/2026-02/"
                 "ESCO-NACE%20rev.%202.1%20crosswalk.xlsx")
NAF_TABLE_URL = ("https://www.insee.fr/fr/statistiques/fichier/8617910/"
                 "Correspondances_inversees_NAF2025-NAFrev2.xlsx")


def ensure_tables(crosswalk=CROSSWALK, naf_table=NAF_TABLE) -> None:
    """Download the two official tables if this checkout does not have them.

    data/external is not versioned; this keeps a fresh clone able to rebuild
    the sector map without anyone hunting for the files.
    """
    import httpx
    for path, url in ((Path(crosswalk), CROSSWALK_URL), (Path(naf_table), NAF_TABLE_URL)):
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=120, follow_redirects=True,
                          headers={"User-Agent": USER_AGENT}) as client:
            response = client.get(url)
            response.raise_for_status()
            path.write_bytes(response.content)


def _naf25_to_rev2(path=NAF_TABLE) -> dict:
    """NAF 2025 sub-class -> NAF rev 2 sub-classes, from INSEE's inverse table."""
    import openpyxl
    sheet = openpyxl.load_workbook(path, read_only=True).worksheets[0]
    out: dict[str, set] = {}
    for row in sheet.iter_rows(min_row=2, values_only=True):
        new, old = (str(row[0] or "").strip(), str(row[3] or "").strip())
        if re.fullmatch(r"\d{2}\.\d{2}[A-Z]", new) and re.fullmatch(r"\d{2}\.\d{2}[A-Z]", old):
            out.setdefault(new, set()).add(old)
    return out


def nace_prefix(code: str) -> str:
    """'K62.1' -> '62.1', 'R86.94' -> '86.94', 'K62' -> '62.'"""
    bare = re.sub(r"^[A-Z]+", "", code.strip())
    return bare if "." in bare else bare + "."


def build_sector_map(crosswalk=CROSSWALK, naf_table=NAF_TABLE) -> dict:
    """ESCO occupation URI -> [Sector], joining the two official tables.

    NACE rev 2.1 and NAF 2025 share their numbering (NAF adds a final letter),
    so a crosswalk code is matched to NAF 2025 sub-classes by prefix, and INSEE's
    table then gives the older NAF rev 2 codes the company API filters on.
    """
    import openpyxl
    ensure_tables(crosswalk, naf_table)
    naf25 = _naf25_to_rev2(naf_table)
    sheet = openpyxl.load_workbook(crosswalk, read_only=True)["ESCO-NACE crosswalk"]
    rows = sheet.iter_rows(values_only=True)
    header = next(rows)
    col = {name: header.index(name) for name in ("ESCO URI", "NACE code", "FR title", "NACE title")}
    sectors: dict[str, list] = {}
    for row in rows:
        uri, code = row[col["ESCO URI"]], row[col["NACE code"]]
        if not uri or not code:
            continue
        prefix = nace_prefix(str(code))
        rev2 = sorted({old for new, olds in naf25.items() if new.startswith(prefix)
                       for old in olds})
        if not rev2:
            continue
        label = row[col["FR title"]] or row[col["NACE title"]] or str(code)
        sectors.setdefault(str(uri).strip(), []).append(
            asdict(Sector(nace=str(code), label=str(label).strip(), naf_rev2=rev2)))
    return sectors


class SectorMap:
    """Cached occupation -> sectors map; built from the xlsx files once."""

    def __init__(self, cache=SECTOR_CACHE):
        self.cache = Path(cache)
        self._map = None

    def _load(self):
        if self._map is not None:
            return self._map
        if self.cache.exists():
            self._map = json.loads(self.cache.read_text(encoding="utf-8"))
        else:
            self._map = build_sector_map()
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps(self._map, ensure_ascii=False), encoding="utf-8")
        return self._map

    def for_occupation(self, occupation_uri: str) -> list:
        return [Sector(**s) for s in self._load().get(occupation_uri, [])]


# ------------------------------------------------------------------ emails
def emails_in(html: str) -> set:
    """Addresses written in a page: mailto links, plain text, and [at]/[dot] forms."""
    found = set()
    for match in EMAIL_RE.findall(html or ""):
        found.add(match.strip(".").lower())
    for local, domain in OBFUSCATED.findall(html or ""):
        domain = re.sub(r"\s*(?:\[\s*(?:dot|point)\s*\]|\(\s*(?:dot|point)\s*\)|\.)\s*",
                        ".", domain, flags=re.I)
        found.add(f"{local}@{domain}".lower())
    # drop image names and the like that happen to look like addresses
    return {e for e in found if not re.search(r"\.(png|jpe?g|gif|svg|webp)$", e)}


def same_organisation(email: str, domain: str) -> bool:
    """Is this address on the company's own domain (or a subdomain of it)?"""
    host = email.rsplit("@", 1)[-1].lower()
    root = domain.lower().removeprefix("www.")
    return host == root or host.endswith("." + root)


def classify(email: str, page_url: str, page_text: str = "") -> int:
    """Rank an address for a spontaneous application; 0 means do not use it.

    3  recruitment address (recrutement@, rh@, jobs@, careers@ ...)
    2  a named person's address published on a recruitment page
    1  generic contact address (contact@, info@ ...)
    """
    local = email.split("@", 1)[0]
    if REJECT_LOCAL.search(local):
        return 0
    if RECRUIT_LOCAL.search(local):
        return 3
    on_career_page = bool(CAREER_PAGE.search(urllib.parse.urlparse(page_url).path)
                          or re.search(r"candidature|recrutement|nous recrutons",
                                       page_text or "", re.I))
    if NOMINATIVE_LOCAL.match(local) and on_career_page:
        return 2
    if GENERIC_LOCAL.match(local):
        return 1
    return 0


# ------------------------------------------------------------------ fetching
def ascii_slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", text)


def domain_candidates(name: str) -> tuple[list, str]:
    """Guesses for a company's site from its registered name, and the word to
    look for on the homepage to confirm it. Same approach as nom.fr / nom.com."""
    words = [w for w in LEGAL_WORDS.sub(" ", ascii_slug(re.sub(r"\(.*?\)", " ", name))).split() if w]
    if not words or len(words) > 4:
        return [], ""
    joined, dashed = "".join(words), "-".join(words)
    if len(joined) < 3:
        return [], ""
    out = []
    for stem in dict.fromkeys([joined, dashed]):
        out += [f"{stem}.fr", f"{stem}.com"]
    return out, joined


def names_of(company: dict) -> list[str]:
    """Every name the register gives the company: legal name, acronym, and the
    trade names (enseignes) of its offices. A firm registered as 'SOCIETE
    INFORMATIQUE DU CENTRE' often runs its site under its trade name."""
    names = [company.get("nom_raison_sociale") or company.get("nom_complet") or "", company.get("sigle") or ""]
    for office in [company.get("siege") or {}] + list(company.get("matching_etablissements") or []):
        names += list(office.get("liste_enseignes") or [])
    return [n for n in dict.fromkeys(n.strip() for n in names if n and n.strip())][:4]


def guesses_for(company: dict) -> list[tuple[str, str]]:
    """(domain, word to find on its homepage) for every name of the company."""
    out = []
    for name in names_of(company):
        domains, needle = domain_candidates(name)
        out += [(d, needle) for d in domains if all(d != x for x, _ in out)]
    return out[:8]


class Fetcher:
    """Polite GET: robots.txt per host, small disk cache, short timeouts."""

    def __init__(self, cache_dir=PAGE_CACHE, client=None, connections: int = 100):
        self.cache_dir = Path(cache_dir)
        self._client = client
        # one client is shared by every worker thread: its pool must hold as many
        # connections as there are workers, or they queue and fail (seen on Kaggle
        # with 160 workers and httpx's default of 100)
        self.connections = connections
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    @property
    def client(self):
        if self._client is None:
            import httpx
            self._client = httpx.Client(
                timeout=httpx.Timeout(TIMEOUT, pool=TIMEOUT * 4), follow_redirects=True,
                limits=httpx.Limits(max_connections=self.connections,
                                    max_keepalive_connections=max(10, self.connections // 4)),
                headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"})
        return self._client

    def close(self):
        """Free every connection: a long run renews its fetcher batch after batch."""
        if self._client is not None:
            try:
                self._client.close()
            finally:
                self._client = None

    def _cache_file(self, url: str) -> Path:
        digest = hashlib.sha1(url.encode()).hexdigest()
        return self.cache_dir / digest[:2] / f"{digest}.html"

    def _raw(self, url: str) -> str | None:
        """GET with a hard ceiling on time and size.

        httpx's timeout applies per network operation, so a server that drips
        its page out a few bytes at a time never trips it -- one such site held
        a worker for minutes during the first live run. Streaming with a
        deadline bounds every page, whatever the server does.
        """
        deadline = time.monotonic() + PAGE_SECONDS
        try:
            with self.client.stream("GET", url) as response:
                kind = response.headers.get("content-type", "text/html")
                if response.status_code != 200 or ("html" not in kind and "text" not in kind):
                    return None
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > PAGE_BYTES or time.monotonic() > deadline:
                        break
                # cut, not just stop: one chunk can already overshoot the ceiling
                data = b"".join(chunks)[:PAGE_BYTES]
                return data.decode(response.encoding or "utf-8", errors="ignore")
        except Exception:                            # noqa: BLE001 - unreachable is an answer
            return None

    def allowed(self, url: str) -> bool:
        parts = urllib.parse.urlparse(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            parser = urllib.robotparser.RobotFileParser()
            text = self._raw(base + "/robots.txt")
            if text is None:
                self._robots[base] = None             # no robots.txt: nothing forbidden
            else:
                parser.parse(text.splitlines())
                self._robots[base] = parser
        parser = self._robots[base]
        return parser is None or parser.can_fetch(USER_AGENT, url)

    def get(self, url: str) -> str | None:
        cached = self._cache_file(url)
        if cached.exists():
            return cached.read_text(encoding="utf-8", errors="ignore")
        if not self.allowed(url):
            return None
        text = self._raw(url)
        if text is not None:
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_text(text, encoding="utf-8")
        return text

    def clear(self):
        shutil.rmtree(self.cache_dir, ignore_errors=True)


# ------------------------------------------------------------------ results
@dataclass
class CompanyLead:
    siren: str
    name: str
    city: str
    naf: str
    sector: str          # the NACE sector that brought the company in
    website: str
    email: str
    email_kind: str      # "recrutement" | "nominative" | "generale"
    source_page: str     # where the address was published
    departement: str = ""
    # The site prints this company's SIREN (French sites must, in their
    # mentions legales). Guessing a domain from a name can land on a namesake;
    # the SIREN on the page is what proves it is the same company.
    siren_on_site: bool = False
    address: str = ""      # street address of the office that matched
    headcount: str = ""    # INSEE size band, in words: "20 à 49 salariés"
    country: str = "FR"    # ISO code; abroad, `departement` holds it too
    origin: str = "sirene"  # sirene | wikidata | etudiant: how the company came in

    def as_dict(self) -> dict:
        return asdict(self)


# INSEE's employee size bands (tranche_effectif_salarie), in words
HEADCOUNT = {"00": "0 salarié", "01": "1 ou 2 salariés", "02": "3 à 5 salariés",
             "03": "6 à 9 salariés", "11": "10 à 19 salariés", "12": "20 à 49 salariés",
             "21": "50 à 99 salariés", "22": "100 à 199 salariés", "31": "200 à 249 salariés",
             "32": "250 à 499 salariés", "41": "500 à 999 salariés",
             "42": "1 000 à 1 999 salariés", "51": "2 000 à 4 999 salariés",
             "52": "5 000 à 9 999 salariés", "53": "10 000 salariés et plus"}


def official_page(siren: str) -> str:
    """The company's public record: the State's directory for a French company,
    its Wikidata page for one abroad, nothing for a site a student added abroad."""
    siren = str(siren or "")
    if siren.startswith("wd:"):
        return f"https://www.wikidata.org/wiki/{siren[3:]}"
    if not siren.isdigit():
        return ""
    return f"https://annuaire-entreprises.data.gouv.fr/entreprise/{siren}"


def departement_of(postcode: str) -> str:
    """'21000' -> '21', '20090' -> '2A', '97400' -> '974'. Empty if unknown."""
    code = (postcode or "").strip()
    if not re.fullmatch(r"\d{5}", code):
        return ""
    if code.startswith("97"):
        return code[:3]
    if code.startswith("20"):                       # Corse
        return "2A" if code < "20200" else "2B"
    return code[:2]


KINDS = {3: "recrutement", 2: "nominative", 1: "generale"}


def resolves(domain: str) -> bool:
    """Does the domain exist at all? Answers in at most DNS_SECONDS.

    A guessed domain that does not exist would otherwise cost an HTTP timeout.
    dnspython rather than socket.getaddrinfo, because the system resolver has no
    timeout parameter and on Windows was seen to hang far longer than an HTTP
    request would.
    """
    import os

    import dns.exception
    import dns.resolver
    servers = [s.strip() for s in os.environ.get("DNS_SERVERS", "").split(",") if s.strip()]
    resolver = dns.resolver.Resolver(configure=not servers)
    if servers:                                       # a long run spreads its lookups over public resolvers
        resolver.nameservers = servers
    resolver.lifetime = DNS_SECONDS
    for kind in ("A", "AAAA"):
        try:
            resolver.resolve(domain, kind)
            return True
        except (dns.resolver.NXDOMAIN, dns.resolver.NoNameservers):
            return False
        except (dns.resolver.NoAnswer, dns.exception.Timeout):
            continue
        except Exception:                            # noqa: BLE001 - unknown = no
            return False
    return False


def location_of(company: dict, departement: str | None = None) -> tuple[str, str, str]:
    """(city, departement, street address) of the office that brought the company in.

    The search API filters by département on any office, not the headquarters:
    a Strasbourg company with a Dijon office matches département 21. The
    student wants the Dijon office, so that is the one kept when it exists.
    """
    for office in company.get("matching_etablissements") or []:
        dep = departement_of(office.get("code_postal") or "")
        if not departement or dep == departement:
            return (office.get("libelle_commune") or "", dep,
                    (office.get("adresse") or "").strip())
    siege = company.get("siege") or {}
    return (siege.get("libelle_commune") or "", departement_of(siege.get("code_postal") or ""),
            (siege.get("adresse") or "").strip())


ARRONDISSEMENT = re.compile(r"\s+\d+(E|ER)?\s+ARRONDISSEMENT.*$", re.I)


def places_of(company: dict) -> tuple[set, set]:
    """Postcodes and town names of the company's headquarters and matching offices."""
    offices = [company.get("siege") or {}] + list(company.get("matching_etablissements") or [])
    codes = {str(o.get("code_postal") or "").strip() for o in offices} - {""}
    towns = {ascii_slug(ARRONDISSEMENT.sub("", str(o.get("libelle_commune") or ""))).strip()
             for o in offices}
    return codes, {t for t in towns if len(t) >= 4}


def mentions_place(text: str, places: tuple[set, set]) -> bool:
    """True when the page shows one of the company's postcodes or towns."""
    codes, towns = places
    if any(re.search(rf"(?<!\d){code}(?!\d)", text) for code in codes):
        return True
    flat = " " + " ".join(ascii_slug(text).split()) + " "
    return any(f" {town} " in flat for town in towns)


def find_contact(company: dict, fetcher: Fetcher,
                 departement: str | None = None, keep_site: bool = False,
                 trace: dict | None = None) -> CompanyLead | None:
    """The company's site and its best published application address, or None.

    keep_site: a verified site that publishes no address is kept too (level 2,
    "apply on their site"), with its careers or contact page; email is then ''.
    trace: filled with why nothing was kept -- no_domain (no guessed name exists),
    no_site (the domains do not answer or do not name the company), time,
    no_address, no_proof (the site does not show the SIREN or the address)."""
    trace = {} if trace is None else trace
    started = time.monotonic()

    def out_of_time() -> bool:
        return time.monotonic() - started > COMPANY_SECONDS

    site = home = None
    # A site known to be the company's (Wikidata, or the student who added it)
    # comes first; otherwise the site is guessed from the company's names.
    known = (company.get("_website") or "").strip().rstrip("/")
    if known:
        if not known.startswith("http"):
            known = "https://" + known
        text = fetcher.get(known + "/")
        if text and not PARKED.search(text[:5000]):
            site, home = known, text
    if not site and company.get("_trusted"):
        trace["why"] = "no_site"
        return None                                   # a given site that does not answer
    if not site:
        guesses = [(g, needle) for g, needle in guesses_for(company)
                   if not out_of_time() and (resolves(g) or resolves("www." + g))]
        trace["domains"] = len(guesses)
        for domain, needle in guesses:
            if out_of_time():
                trace["why"] = "time"
                return None
            for url in (f"https://{domain}/", f"https://www.{domain}/"):
                text = fetcher.get(url)
                if text and needle in ascii_slug(text).replace(" ", "") and not PARKED.search(text[:5000]):
                    site, home = url.rstrip("/"), text
                    break
            if site:
                break
    if not site:
        trace["why"] = "no_site" if trace.get("domains") else "no_domain"
        return None
    trace["site"] = site
    domain = urllib.parse.urlparse(site).netloc.removeprefix("www.")

    pages = {site + path for path in PAGES}
    for href in re.findall(r'href="([^"#]+)"', home or "")[:400]:
        if CAREER_LINK.search(href) or LEGAL_LINK.search(href):
            absolute = urllib.parse.urljoin(site + "/", href)
            if urllib.parse.urlparse(absolute).netloc.removeprefix("www.") == domain:
                pages.add(absolute.split("?")[0].rstrip("/"))
    best = (0, "", "")
    siren = re.sub(r"\D", "", str(company.get("siren", "")))
    siren_on_site = place_on_site = False
    careers = ""
    places = places_of(company)
    # Recruitment pages first, then the legal notice (where the SIREN is), then
    # the rest -- and the homepage always, since it is already fetched and often
    # carries the only address. Sorting on the URL as well makes the order
    # deterministic: `pages` is a set, and ties used to follow string-hash
    # order, which dropped the homepage from the cut in roughly one run in three.
    others = sorted(pages - {site}, key=lambda u: (
        0 if CAREER_PAGE.search(u) else 1 if LEGAL_LINK.search(u) else 2, u))
    ordered = [site] + others[:9]
    for url in ordered:
        if out_of_time():
            break
        text = home if url == site else fetcher.get(url)
        if not text:
            continue
        if not careers and url != site and CAREER_PAGE.search(url):
            careers = url
        if siren and siren in re.sub(r"[\s. ]", "", text):
            siren_on_site = True
        if not place_on_site and mentions_place(text, places):
            place_on_site = True
        for email in emails_in(text):
            if not same_organisation(email, domain):
                continue
            rank = classify(email, url, text)
            if rank > best[0]:
                best = (rank, email, url)
        if best[0] == 3 and siren_on_site:
            break
    if best[0] == 0 and not keep_site:
        trace["why"] = "no_address"
        return None
    # The name on the homepage is not proof: andre.fr matched a Beaune firm
    # called ANDRE and is a shoe brand; essentiel.com is not the Dijon
    # restaurant L'ESSENTIEL. A student would write to the wrong company. So
    # the site must also show this company's SIREN or one of its postcodes or
    # towns, or it is not used. A site Wikidata or the student gives for this
    # very company needs no such proof.
    if not (siren_on_site or place_on_site or company.get("_trusted")):
        trace["why"] = "no_proof"
        return None
    if company.get("_country"):                        # abroad: no French register
        city, dep, address = company.get("_city", ""), company["_country"], ""
    else:
        city, dep, address = location_of(company, departement)
    return CompanyLead(
        siren=str(company.get("siren", "")), name=company.get("nom_complet", ""),
        city=city, naf=company.get("activite_principale") or "",
        sector=company.get("_sector", ""), website=site, email=best[1],
        email_kind=KINDS.get(best[0], "site"), source_page=best[2] or careers or site,
        departement=dep, siren_on_site=siren_on_site, address=address,
        headcount=HEADCOUNT.get(str(company.get("tranche_effectif_salarie") or ""), ""),
        country=company.get("_country") or "FR", origin=company.get("_origin") or (
            "wikidata" if company.get("_country") else "sirene"))


# ------------------------------------------------------------------ recheck
def recheck(graph, base=None, fetcher: Fetcher | None = None, limit: int = 150, days: int = 90) -> dict:
    """Visit again the companies a student reported and those verified longest
    ago: same checks as the first time. An address still published stays (its
    date is refreshed); a site that still shows the company but no address
    drops to level 2; a site that no longer answers or shows it, to level 3."""
    fetcher = fetcher or Fetcher()
    done = {"checked": 0, "still": 0, "site_only": 0, "unverified": 0}
    for row in graph.stale_companies(days=days, limit=limit):
        siren = str(row["siren"])
        firm = None
        if base is not None and siren.isdigit():
            firm = base.by_siren(siren)
        if firm is None:
            postcode = next(iter(re.findall(r"\d{5}", row.get("address") or "")), "")
            firm = {"siren": siren, "nom_complet": row.get("name", ""), "activite_principale": row.get("naf", ""),
                    "siege": {"code_postal": postcode, "libelle_commune": row.get("city", "")}}
        firm = {**firm, "_website": row["website"], "_origin": row.get("origin") or "sirene"}
        if not siren.isdigit():                          # abroad, or added by a student abroad
            firm.update({"_trusted": True, "_country": row.get("country") or "", "_city": row.get("city", "")})
        lead = find_contact(firm, fetcher, row.get("departement") or None, keep_site=True)
        done["checked"] += 1
        if lead is None:
            graph.set_unverified(siren)
            done["unverified"] += 1
            continue
        lead.naf = lead.naf or row.get("naf", "")
        graph.upsert_companies([lead])
        done["still" if lead.email else "site_only"] += 1
    fetcher.clear()
    return done


# ------------------------------------------------------------------ batches
class Ledger:
    """Companies already tried, kept across batches so none comes back.

    Deliberately not part of the page cache: clearing the cache after each batch
    must not make the next batch repeat the previous one.
    """

    def __init__(self, path=LEDGER):
        self.path = Path(path)
        data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.tried: set = set(data.get("tried", []))
        self.shown: dict = data.get("shown", {})
        self.cursors: dict = data.get("cursors", {})

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"tried": sorted(self.tried), "shown": self.shown,
                                         "cursors": self.cursors}, ensure_ascii=False, indent=1),
                             encoding="utf-8")

    def reset(self):
        self.tried, self.shown, self.cursors = set(), {}, {}
        self.save()


def search_page(naf_codes, departement: str | None, page: int, client=None) -> tuple[list, int]:
    """One page of active companies with these activity codes."""
    import httpx
    params = {"activite_principale": ",".join(naf_codes), "etat_administratif": "A",
              "tranche_effectif_salarie": TRANCHES, "est_entrepreneur_individuel": "false",
              "per_page": 25, "page": page}
    if departement:
        params["departement"] = departement
    owner = client or httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT})
    try:
        response = owner.get(API, params=params)
        response.raise_for_status()
        data = response.json()
    finally:
        if client is None:
            owner.close()
    return data.get("results") or [], int(data.get("total_pages") or 0)


# The catalogue: at least MINIMUM companies per student when France has them.
MINIMUM = 500
POOL = 1500              # nearest companies read per job from the SIRENE base
PER_PAGE = 50
RELATED_JACCARD = 0.15   # a job this close by shared skills counts as nearby
FEW_SECTORS = 3          # up to this many sectors, all count as the job's own
TOP_SECTORS = 4          # beyond, the closest few (by the retriever) come first
SECTOR_MARGIN = 0.04     # ... those within this cosine of the closest
BANDS = ("dans ton département", "à moins de 100 km", "à moins de 300 km", "ailleurs en France")
LEVELS = {1: "Candidature par e-mail", 2: "Postuler sur leur site", 3: "Entreprise du secteur"}



def search_name(text: str, client=None) -> list:
    """Active companies of the French register matching a name (or a site's name)."""
    import httpx
    owner = client or httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT})
    try:
        response = owner.get(API, params={"q": text, "etat_administratif": "A", "per_page": 5})
        response.raise_for_status()
        return response.json().get("results") or []
    finally:
        if client is None:
            owner.close()


def site_of(text: str) -> str:
    """'www.acadir.fr/contact' -> 'https://acadir.fr'; '' when it is not an address."""
    text = (text or "").strip()
    if not text:
        return ""
    parsed = urllib.parse.urlparse(text if "://" in text else "https://" + text)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,24}", host) or host.endswith(("linkedin.com", "indeed.com",
                                                                                 "facebook.com", "google.com")):
        return ""
    return f"https://{host}"


def add_company(website: str, name: str = "", country: str = "FR", fallback_naf: str = "",
                fetcher: Fetcher | None = None, search=search_name) -> tuple[CompanyLead | None, str]:
    """A company a student knows, added to the graph for every student.

    In France the site is matched to the register: the company must print its
    SIREN or its address on that site, like every company the crawler finds.
    Abroad there is no register to check against; the site the student gives
    is taken as the company's, and the address must still be published there.
    Returns (lead, "") or (None, why it was not added)."""
    from src.cv_pipeline import wikidata
    fetcher = fetcher or Fetcher()
    site = site_of(website)
    if not site:
        return None, "Donne l'adresse du site de l'entreprise (ex. entreprise.fr)."
    host = urllib.parse.urlparse(site).hostname or ""
    country = (country or "FR").upper()
    if country != "FR":
        if not wikidata.is_country(country):
            return None, "Pays non pris en charge."
        company = {"siren": f"web:{host}", "nom_complet": name.strip() or host.split(".")[0].capitalize(),
                   "_website": site, "_trusted": True, "_country": country, "_city": "",
                   "activite_principale": fallback_naf, "_origin": "etudiant"}
        lead = find_contact(company, fetcher)
        return (lead, "") if lead else (None, "Aucune adresse de candidature publiée sur ce site.")
    stem = host.split(".")[0].replace("-", " ")
    candidates = []
    for text in dict.fromkeys(x for x in (name.strip(), stem) if x):
        for company in search(text):
            if all(company.get("siren") != c.get("siren") for c in candidates):
                candidates.append(company)
    if not candidates:
        return None, "Aucune entreprise active de ce nom dans le registre SIRENE."
    found_address = False
    for company in candidates[:6]:
        company = {**company, "_website": site, "_origin": "etudiant"}
        lead = find_contact(company, fetcher)
        if lead:
            return lead, ""
        found_address = found_address or bool(fetcher.get(site + "/"))
    return None, ("Ce site ne montre ni le SIREN ni l'adresse d'une entreprise du registre portant ce nom, "
                  "ou n'y publie aucune adresse de candidature." if found_address
                  else "Le site ne répond pas.")


class CompanyFinder:
    """Collects companies with a published application address, for given NAF codes.

    This is ingestion, not recommendation: what it finds goes into the graph,
    and the recommendation is a graph query over what the graph holds. The NAF
    codes it is asked about come from the graph too (Occupation -> Sector -> NAF).
    """

    def __init__(self, fetcher: Fetcher | None = None, ledger: Ledger | None = None,
                 search=None, sites=None, abroad=None):
        from src.cv_pipeline import wikidata
        from src.cv_pipeline.company_base import default_base
        self.fetcher = fetcher or Fetcher()
        self.ledger = ledger or Ledger()
        if search is None:
            # our own SIRENE base when it has been extracted (no quota, nearest
            # offices first), else the State's public API
            base = default_base()
            search = base.page_function() if base.available() else search_page
        self.search = search
        self.sites = sites or wikidata.official_sites
        self.abroad = abroad or wikidata.companies_abroad

    def collect(self, naf_codes, departement: str | None = None,
                needed: int = BATCH_SIZE, progress=None) -> dict:
        """Find at least `needed` new companies with an address, if they exist.

        Every company examined is remembered in the ledger, found or not, so a
        site without a published address is not crawled again next batch. All
        leads found are returned -- even beyond `needed` -- because they go into
        the graph and serve the next batches. `progress(found, tried)` is called
        as companies come in.
        """
        from src.cv_pipeline import wikidata
        codes = sorted(set(naf_codes))
        if not codes:
            return {"leads": [], "tried": 0, "exhausted": True}
        abroad = wikidata.is_country(departement)
        key = ",".join(codes) + f"|{departement or ''}"
        page = int(self.ledger.cursors.get(key, 1))
        leads, sites, tried, exhausted = [], [], 0, False

        while len(leads) < needed and tried < MAX_TRIED:
            if abroad:
                try:
                    results = self.abroad(codes, departement.upper(), offset=(page - 1) * 50, limit=50)
                except Exception:                        # noqa: BLE001 - Wikidata down or limited
                    results, exhausted = [], True
                    break
                total_pages = page + 1 if len(results) == 50 else page
            else:
                results, total_pages = self.search(codes, departement, page)
                # the official site Wikidata knows, when it knows one (large firms)
                sites = self.sites([c.get("siren") for c in results]) if results else {}
                for c in results:
                    if str(c.get("siren")) in sites:
                        c["_website"] = sites[str(c.get("siren"))]
            fresh = [c for c in results if str(c.get("siren")) not in self.ledger.tried]
            pool = ThreadPoolExecutor(max_workers=CONCURRENCY)
            futures = {pool.submit(find_contact, c, self.fetcher, departement, True): c
                       for c in fresh}
            try:
                for future in as_completed(futures, timeout=RESULTS_PAGE_SECONDS):
                    company = futures.pop(future)
                    tried += 1
                    self.ledger.tried.add(str(company.get("siren")))
                    try:
                        lead = future.result()
                    except Exception:                    # noqa: BLE001 - skip one site
                        lead = None
                    if lead and lead.email:
                        leads.append(lead)
                    elif lead:
                        sites.append(lead)                # level 2: verified site, no address
                    if progress:
                        progress(len(leads), tried)
            except FuturesTimeout:
                # the stragglers are dropped, and remembered as tried: a site
                # that slow is not one to send a student to
                for company in futures.values():
                    tried += 1
                    self.ledger.tried.add(str(company.get("siren")))
                if progress:
                    progress(len(leads), tried)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            if not results or page >= total_pages:
                exhausted = True
                break
            page += 1
            time.sleep(0.2)                              # the API allows 7 requests/s
        self.ledger.cursors[key] = page
        self.ledger.save()
        return {"leads": leads, "sites": sites, "tried": tried, "exhausted": exhausted}


class CompanyRecommender:
    """Objective 4 as GraphRAG: retrieve on the graph, collect only what is missing.

    1. Retrieval on the graph. The student's skills (found and deduced) are
       matched to the occupations that require them, by Jaccard overlap; an
       explicit target job, if given, comes first.
    2. Traversal. Occupation -> Sector -> NAF <- Company gives companies, each
       with the path that justifies it.
    3. Only if the graph holds fewer than a batch, the collector looks for more
       companies under those NAF codes and writes them into the graph, and the
       traversal runs again. The graph grows as students use the platform.

    The page cache is cleared at the start of each batch -- the student is done
    with the previous one -- while the ledger keeps which companies were shown,
    so no company comes back.
    """

    def __init__(self, graph, finder: CompanyFinder | None = None):
        self.graph = graph
        self.finder = finder or CompanyFinder()

    @property
    def ledger(self) -> Ledger:
        return self.finder.ledger

    def occupations(self, skill_uris, target: dict | None = None, limit: int = 6) -> list:
        """The jobs the student is matched to, with weights and the shared skills."""
        found = []
        if target and target.get("uri"):
            if target.get("evidence"):
                # what the gap established for this job -- covered, plausible
                # and deduced -- which is more than raw URI overlap: a data CV
                # shares no essential skill URI with `data scientist`, yet the
                # deduction stage finds `data science` in its sentences
                shared = list(dict.fromkeys(target["evidence"]))
            else:
                held = set(skill_uris)
                shared = [s["label"] for s in self.graph.skills(target["uri"], relation="essential")
                          if s["uri"] in held]
            found.append({"uri": target["uri"], "title": target.get("title", ""),
                          "weight": 1.0, "shared_skills": shared, "chosen": True})
        for row in self.graph.rank_occupations_for_skills(skill_uris, limit=limit):
            if any(row["uri"] == o["uri"] for o in found):
                continue
            # below any explicit target: a job the student named outranks one
            # the graph inferred
            found.append({"uri": row["uri"], "title": row["title"],
                          "weight": round(0.9 * float(row["score"]), 4),
                          "shared_skills": row["shared_skills"], "chosen": False})
        return found

    def next_batch(self, skill_uris, target: dict | None = None,
                   departement: str | None = None, size: int = BATCH_SIZE,
                   progress=None, shown: dict | None = None) -> dict:
        """The next companies for this student. `shown` is what this student was
        already shown (per account); without it, the shared ledger's list is used.
        The sites already examined (`tried`) stay shared either way, so no site is
        crawled twice whoever asks."""
        seen = self.ledger.shown if shown is None else shown
        self.finder.fetcher.clear()
        occupations = self.occupations(skill_uris, target)
        if not occupations:
            return {"occupations": [], "companies": [], "collected": 0}
        exclude = list(seen)
        query = [{"uri": o["uri"], "weight": o["weight"],
                  "shared_skills": o["shared_skills"]} for o in occupations]

        companies = self._recommend(query, exclude, size, departement)
        collected, exhausted = 0, False
        if len(companies) < size:
            # Collect under the named target's sectors only, when there is one.
            # Inferred jobs can be weak -- a data CV matched `computer science
            # lecturer` at Jaccard 0.036, which pulled a higher-education
            # company in -- so they rank what the graph holds but do not steer
            # the crawl. Without a target, the best inferred jobs are used.
            chosen = [o for o in occupations if o["chosen"]] or occupations[:2]
            codes = []
            for o in chosen:
                for code in self.graph.naf_codes_for([o["uri"]]):
                    if code not in codes:
                        codes.append(code)
            result = self.finder.collect(codes[:12], departement,
                                         needed=size - len(companies), progress=progress)
            collected = self.graph.upsert_companies(result["leads"])
            self.graph.upsert_companies(result.get("sites", []))
            exhausted = bool(result.get("exhausted"))
            companies = self._recommend(query, exclude, size, departement)

        for row in companies:
            company = row["company"]
            seen[company["siren"]] = company.get("website", "")
        self.ledger.save()
        return {"occupations": occupations, "companies": companies, "collected": collected,
                "exhausted": exhausted}

    def in_graph(self, skill_uris, target: dict | None = None,
                 departement: str | None = None, size: int = BATCH_SIZE,
                 shown: dict | None = None) -> list:
        """What the graph can recommend right now, with no side effect.

        Lets the interface show these at once while a collection runs, instead
        of a progress line alone.
        """
        occupations = self.occupations(skill_uris, target)
        query = [{"uri": o["uri"], "weight": o["weight"],
                  "shared_skills": o["shared_skills"]} for o in occupations]
        seen = self.ledger.shown if shown is None else shown
        return self._recommend(query, list(seen), size, departement) if query else []

    def prefetch(self, skill_uris, target: dict | None = None,
                 departement: str | None = None, size: int = BATCH_SIZE,
                 shown: dict | None = None) -> int:
        """Collect the next batch into the graph ahead of time, showing nothing.

        Collecting runs at about one usable company per 30 s -- most sites
        publish no address -- so the interface fills the graph in the background
        while the student works through the current 20, and "20 more" then
        reads the graph instead of waiting on the crawl.
        """
        occupations = self.occupations(skill_uris, target)
        if not occupations:
            return 0
        query = [{"uri": o["uri"], "weight": o["weight"],
                  "shared_skills": o["shared_skills"]} for o in occupations]
        seen = self.ledger.shown if shown is None else shown
        waiting = self._recommend(query, list(seen), size, departement)
        if len(waiting) >= size:
            return 0
        chosen = [o for o in occupations if o["chosen"]] or occupations[:2]
        codes = []
        for o in chosen:
            for code in self.graph.naf_codes_for([o["uri"]]):
                if code not in codes:
                    codes.append(code)
        result = self.finder.collect(codes[:12], departement, needed=size - len(waiting))
        self.graph.upsert_companies(result.get("sites", []))
        return self.graph.upsert_companies(result["leads"])

    # ------------------------------------------------------------ catalogue
    def suggested_sectors(self, job: dict, encoder=None) -> dict:
        """{NAF code: label} the retriever adds to the job's official sectors (sector_suggest.py)."""
        if encoder is None or not hasattr(self.graph, "occupation_text"):
            return {}
        from src.cv_pipeline.sector_suggest import suggest
        title, description = self.graph.occupation_text(job["uri"])
        try:
            found = suggest(title or job.get("title", ""), description, encoder)
        except Exception:                                # noqa: BLE001 - the official sectors still work
            return {}
        return {s["code"]: s["label"] for s in found}

    def sector_tiers(self, job: dict, encoder=None, suggested: dict | None = None) -> list[list[str]]:
        """The job's NAF codes in two tiers: its most relevant sectors, then the rest.

        The ESCO-NACE crosswalk is broad for some jobs -- "chemical engineer" is
        linked to all 22 manufacturing sectors, coffee roasting included -- so
        when a job has more than a few sectors, the fine-tuned retriever ranks
        them by how close their label is to the job, and the closest come first.
        It is narrow for others ("mechanical engineer": engineering firms only),
        so the sectors the retriever suggests (`suggested`) join the first tier."""
        extra = sorted(suggested or {})
        sectors = self.graph.sectors_for(job["uri"]) if hasattr(self.graph, "sectors_for") else []
        if not sectors:
            codes = self.graph.naf_codes_for([job["uri"]])
            return [sorted(set(codes) | set(extra))]
        if len(sectors) <= FEW_SECTORS or encoder is None:
            return [sorted({c for s in sectors for c in s["naf"]} | set(extra))]
        texts = [f"query: {job.get('title', '')}"] + [f"query: {s['label'] or s['code']}" for s in sectors]
        vectors = encoder.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
        scores = vectors[1:] @ vectors[0]
        ranked = sorted(zip(scores.tolist(), sectors), key=lambda x: -x[0])
        best = ranked[0][0]
        top = [s for score, s in ranked if score >= best - SECTOR_MARGIN][:TOP_SECTORS]
        first = sorted({c for s in top for c in s["naf"]} | set(extra))
        rest = sorted({c for s in sectors for c in s["naf"]} - set(first))
        return [first, rest] if rest else [first]

    def catalogue(self, target: dict, departement: str | None = None, page: int = 1,
                  per_page: int = PER_PAGE, minimum: int = MINIMUM, base=None, encoder=None,
                  level: int = 0, query: str = "") -> dict:
        """Every company of the student's field, ranked, at least `minimum` when France has them.

        The graph alone holds the companies already verified; the SIRENE base
        holds all of them. So the list is built from the base -- every active
        company of 6 employees or more in the target's activities, nearest
        first -- and the graph says, for each, what is known of it:

          level 1  "candidature par e-mail"  -- an address published on its site;
          level 2  "postuler sur leur site"  -- its site verified, no address.
        A company known only from the register (level 3) is not listed: the student could not apply
        from the platform, only look for it elsewhere.

        Ranked by distance band (departement, < 100 km, < 300 km, France), then
        level, then distance. When the target's activities have fewer than
        `minimum` companies in France, the activities of the closest jobs in
        the graph (shared skills) are added after them, and say so."""
        from src.cv_pipeline import wikidata
        from src.cv_pipeline.company_base import default_base
        base = base or default_base()
        departement = (departement or "").strip().upper() or None
        if wikidata.is_country(departement) or not base.available():
            return self._graph_catalogue(target, departement, page, per_page, level, query)
        near = base.centre(departement) if departement else None
        jobs = [{"uri": target["uri"], "title": target.get("title", ""), "related": False}]
        jobs += [{"uri": r["uri"], "title": r["title"], "related": True}
                 for r in self.graph.related_occupations(target["uri"], limit=6) if r["jaccard"] >= RELATED_JACCARD]
        pool, seen, used = [], set(), set()
        added = {}
        for job in jobs:
            if job["related"] and len(pool) >= minimum:
                break
            suggested = self.suggested_sectors(job, encoder)
            official = set(self.graph.naf_codes_for([job["uri"]]))
            job["suggested"] = {c: l for c, l in suggested.items() if c not in official}
            if not job["related"]:
                added = job["suggested"]
            for tier, tier_codes in enumerate(self.sector_tiers(job, encoder, job["suggested"])):
                codes = [c for c in tier_codes if c not in used]
                used.update(codes)
                if not codes or (tier and len(pool) >= POOL):
                    continue
                # only the companies a student can apply to (an address or a site verified), nearest first:
                # a company known only from the register would send the student to look for it elsewhere
                verified = self.graph.verified_sirens(codes)
                firms, _ = base.search(codes, None, 1, POOL, near, sirens=verified)
                for firm in firms:
                    if firm["siren"] not in seen:
                        seen.add(firm["siren"])
                        pool.append(({**job, "tier": tier}, firm))
        known = self.graph.companies_by_siren([f["siren"] for _, f in pool])
        rows = [catalogue_row(job, firm, known.get(firm["siren"]), departement, target.get("title", ""))
                for job, firm in pool]
        rows = [r for r in rows if r["level"] in (1, 2)]   # a site or an address: never the register alone
        rows.sort(key=lambda r: (r["related"], r["tier"], r["band"], r["level"],
                                 r["distance_km"] if r["distance_km"] is not None else 1e9, r["name"]))
        everything = rows
        rows = filter_rows(rows, level, query)           # the list's filters apply to all of it, then pages
        start = (max(page, 1) - 1) * per_page
        return {"total": len(everything), "shown": len(rows), "page": page, "per_page": per_page,
                "pages": max(1, -(-len(rows) // per_page)),
                "levels": {str(n): sum(r["level"] == n for r in everything) for n in (1, 2, 3)},
                "bands": {BANDS[n]: sum(r["band"] == n for r in everything) for n in range(len(BANDS))},
                "related_jobs": sorted({r["occupation"] for r in everything if r["related"]}),
                "suggested_sectors": [{"code": c, "label": l} for c, l in sorted(added.items())],
                "centre": near, "companies": rows[start:start + per_page]}

    def _graph_catalogue(self, target, departement, page, per_page, level=0, query=""):
        """Abroad (or without the SIRENE base): the companies the graph holds."""
        found = self._recommend([{"uri": target["uri"], "weight": 1.0, "shared_skills": []}], [], 1000, departement)
        rows = [{"siren": r["company"]["siren"], "name": display_name(r["company"]["name"]),
                 "town": r["company"].get("city", ""), "departement": r["company"].get("departement", ""),
                 "distance_km": None, "headcount": r["company"].get("headcount", ""), "naf": r["company"].get("naf", ""),
                 "level": 1, "band": 0, "related": False, "tier": 0, "occupation": target.get("title", ""),
                 "email": r["company"]["email"], "email_kind": r["company"]["email_kind"],
                 "website": r["company"]["website"], "apply_page": r["company"]["source_page"],
                 "official_page": official_page(r["company"]["siren"]),
                 "mailto": mailto(r["company"], target.get("title", "") or "stage")} for r in found]
        everything, rows = rows, filter_rows(rows, level, query)
        start = (max(page, 1) - 1) * per_page
        return {"total": len(everything), "shown": len(rows), "page": page, "per_page": per_page,
                "pages": max(1, -(-len(rows) // per_page)),
                "levels": {"1": len(everything), "2": 0, "3": 0}, "bands": {}, "related_jobs": [], "centre": None,
                "companies": rows[start:start + per_page]}

    def _recommend(self, query, exclude, size, departement):
        return self.graph.recommend_companies(query, exclude=exclude, limit=size,
                                              departement=departement)


def filter_rows(rows: list, level: int = 0, query: str = "") -> list:
    """Rows of one level (0: all) whose name, town or activity holds every word of `query`."""
    words = ascii_slug(query or "").split()
    out = []
    for r in rows:
        if level and r["level"] != level:
            continue
        if words:
            text = ascii_slug(f"{r['name']} {r['town']} {r.get('naf_label', '')}")
            if not all(w in text for w in words):
                continue
        out.append(r)
    return out


def band_of(firm: dict, departement: str | None) -> int:
    offices = firm.get("matching_etablissements") or []
    if departement and any(departement_of(o.get("code_postal") or "") == departement for o in offices):
        return 0
    km = firm.get("distance_km")
    if km is None:
        return 3
    return 1 if km < 100 else 2 if km < 300 else 3


def catalogue_row(job: dict, firm: dict, known: dict | None, departement: str | None, target_title: str) -> dict:
    """One line of the catalogue: the register's facts, and what the graph verified."""
    offices = firm.get("matching_etablissements") or []
    office = next((o for o in offices if departement and departement_of(o.get("code_postal") or "") == departement),
                  offices[0] if offices else firm.get("siege") or {})
    from src.cv_pipeline.sector_suggest import naf_label
    known = known or {}
    email = known.get("email") or ""
    level = 1 if email else 2 if known.get("website") else 3
    row = {"siren": firm["siren"], "name": display_name(firm.get("nom_complet") or ""),
           "town": office.get("libelle_commune", ""), "departement": departement_of(office.get("code_postal") or ""),
           "address": office.get("adresse", ""), "distance_km": firm.get("distance_km"),
           "headcount": HEADCOUNT.get(str(firm.get("tranche_effectif_salarie") or ""), ""),
           "naf": office.get("activite_principale") or firm.get("activite_principale") or "",
           "naf_label": naf_label(office.get("activite_principale") or firm.get("activite_principale") or ""),
           "level": level, "band": band_of(firm, departement), "related": job["related"], "occupation": job["title"],
           "tier": job.get("tier", 0),
           "suggested_sector": (job.get("suggested") or {}).get(office.get("activite_principale") or ""),
           "lat": office.get("latitude"), "lon": office.get("longitude"),
           "email": email, "email_kind": known.get("email_kind", ""), "website": known.get("website", ""),
           "apply_page": known.get("source_page", ""), "official_page": official_page(firm["siren"]), "mailto": ""}
    if email:
        row["mailto"] = mailto({"name": firm.get("nom_complet") or "", "email": email}, target_title or "stage")
    return row


REGISTER_NOTES = {"VOIR OBS", "VOIR OBSERVATIONS"}


def display_name(name: str) -> str:
    """The register's name without its noise, for a letter or a card.

    'ACADIR (ACADIR)' -> 'ACADIR'; 'ANDRE LE GROUPE (VOIR OBS) (A.L.G.)' ->
    'ANDRE LE GROUPE'. A bracket is dropped when it repeats the name, is its
    acronym or is a register note; one that adds information
    ('QINTENS (FIDUCIAIRE LYONNAISE)') is kept.
    """
    name = (name or "").strip()
    base = name.split("(", 1)[0].strip()
    if not base:
        return name
    initials = "".join(w[0] for w in re.findall(r"[a-z0-9]+", ascii_slug(base))).upper()
    kept = []
    for group in re.findall(r"\(([^()]*)\)", name):
        text = group.strip()
        letters = re.sub(r"[^A-Za-z0-9]", "", text).upper()
        if (not text or text.upper() in base.upper() or text.upper() in REGISTER_NOTES
                or (len(letters) >= 2 and initials.startswith(letters))
                or text.upper() in (k.upper() for k in kept)):
            continue
        kept.append(text)
    return base + "".join(f" ({k})" for k in kept)


def mailto(lead, target_job: str) -> str:
    """A mailto: link that opens the student's mail app with the letter drafted.

    `lead` is a CompanyLead or the company dict the graph returns. mailto cannot
    attach a file -- the student adds their CV in the mail app.
    """
    data = lead if isinstance(lead, dict) else lead.as_dict()
    subject = f"Candidature spontanée — {target_job}"
    body = (f"Madame, Monsieur,\n\n"
            f"Étudiant(e) intéressé(e) par l'activité de {display_name(data['name'])}, "
            f"je me permets de "
            f"vous adresser ma candidature spontanée pour un stage en tant que "
            f"{target_job}.\n\n"
            f"Vous trouverez mon CV en pièce jointe. Je serais heureux(se) d'échanger "
            f"avec vous sur les besoins de votre équipe.\n\n"
            f"Je vous prie d'agréer, Madame, Monsieur, mes salutations distinguées.\n")
    query = urllib.parse.urlencode({"subject": subject, "body": body},
                                   quote_via=urllib.parse.quote)
    return f"mailto:{data['email']}?{query}"
