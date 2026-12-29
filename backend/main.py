"""FastAPI application: the API under /api, and the Angular build at /.

    python -m backend                      # http://127.0.0.1:8000
    uvicorn backend.main:app --reload      # during development

Accounts: every route needs a logged-in student, except /api/health,
/api/metrics and /api/auth/*. The session is an HttpOnly cookie (auth.py);
each account has its own profile and applications in MongoDB (accounts.py).
Routes under /api/admin need the "admin" role.

Short answers (health, matching an experience, the tracker) are plain
requests. Long ones (company search, letters, skills with deduction, the
advisor) start a job and return its id at once; GET /api/jobs/{id} gives the
progress and then the result (see jobs.py) -- to the account that started it.

Personal data: an uploaded CV is read and deleted in the same request. Its
text is kept on the account only if the student chose so (keep_cv). Activity
events never contain a CV or a letter.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend import accounts, auth, runtime, services
from backend.jobs import jobs
from backend.metrics import METRICS

FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "dist" / "frontend" / "browser"
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_TEXT = 40_000


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.environ.get("WARM_UP", "1") not in ("0", "false", "no"):
        runtime.warm_up()
    if os.environ.get("SIRENE_AUTO_UPDATE", "1") not in ("0", "false", "no"):
        runtime.start_sirene_updates()                # companies kept current while the platform runs
    yield


app = FastAPI(title="Orientation GraphRAG", version="1.1.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")
# the pages and their scripts travel compressed: four times lighter on a slow connection
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(CORSMiddleware,
                   allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:4200").split(","),
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


# ------------------------------------------------------------------- accounts
def current_user(og_session: Annotated[str | None, Cookie()] = None) -> dict:
    user = auth.user_for(og_session)
    if user is None:
        raise HTTPException(401, "Connecte-toi pour continuer.")
    return user


def admin_user(user: Annotated[dict, Depends(current_user)]) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(403, "Réservé aux administrateurs.")
    return user


Me = Annotated[dict, Depends(current_user)]
Admin = Annotated[dict, Depends(admin_user)]


def tracker_of(user: dict):
    return accounts.AccountTracker(user["_id"])


# ------------------------------------------------------------------ requests
class CvText(BaseModel):
    cv_text: str = Field("", max_length=MAX_TEXT)


class Register(BaseModel):
    email: str = Field(..., max_length=120)
    password: str = Field(..., max_length=200)
    name: str = Field("", max_length=80)
    keep_cv: bool = False


class Login(BaseModel):
    email: str = Field(..., max_length=120)
    password: str = Field(..., max_length=200)


class ProfileUpdate(BaseModel):
    target_job: str | None = Field(None, max_length=120)
    target_uri: str | None = Field(None, max_length=200)
    target_title: str | None = Field(None, max_length=200)
    departement: str | None = Field(None, max_length=3)
    file_name: str | None = Field(None, max_length=200)
    objective: dict | None = None
    cv_text: str | None = Field(None, max_length=MAX_TEXT)
    keep_cv: bool | None = None


class MatchRequest(BaseModel):
    experiences: list[str] = Field(..., max_length=40)
    top_n: int = Field(5, ge=1, le=10)
    use_reranker: bool = True
    threshold: float | None = Field(None, ge=0, le=0.95)


class SkillsRequest(CvText):
    target_job: str = Field("", max_length=120)
    target_uri: str | None = Field(None, max_length=200)


class AdvisorRequest(CvText):
    question: str = Field(..., min_length=3, max_length=1000)


class CompanySearch(CvText):
    target_job: str = Field(..., min_length=2, max_length=120)
    target_uri: str | None = Field(None, max_length=200)
    departement: str = Field("", max_length=3)


class CompanyAdd(BaseModel):
    website: str = Field(..., min_length=4, max_length=200)
    name: str = Field("", max_length=120)
    country: str = Field("FR", min_length=2, max_length=2)
    target_job: str = Field("", max_length=120)
    target_uri: str | None = Field(None, max_length=200)


class OfferSearch(BaseModel):
    target_job: str = Field(..., min_length=2, max_length=120)
    target_uri: str | None = Field(None, max_length=200)
    departement: str = Field("", max_length=3)


class ResolveRequest(BaseModel):
    text: str = Field("", max_length=120)


class LetterRequest(CvText):
    company: dict
    path: dict = {}
    target_job: str = Field(..., min_length=2, max_length=120)


class NewApplication(BaseModel):
    company: dict
    target_job: str = Field(..., min_length=2, max_length=120)
    letter: str = Field("", max_length=8000)
    personalised: bool = False


class StatusChange(BaseModel):
    status: Literal["envoyée", "relancée", "entretien", "offre", "refus", "abandonnée"]
    note: str = Field("", max_length=300)


class Feedback(BaseModel):
    tab: Literal["conseiller", "entreprises", "competences"]
    useful: bool
    comment: str = Field("", max_length=1000)
    context: dict = {}


class RoleChange(BaseModel):
    role: Literal["student", "admin"]


def _need_cv(text: str):
    if not (text or "").strip():
        raise HTTPException(422, "Il faut un CV : importe-le ou colle son texte dans Mon profil.")


def _need_job(text: str, uri: str | None):
    """Refuse at once a target that names no job, instead of a failed job later."""
    from src.cv_pipeline.match import clean_title
    if not uri and (text or "").strip() and not clean_title(text):
        raise HTTPException(422, f"« {text} » ne dit pas quel métier : indique-le, par exemple "
                                 "« data scientist » ou « stage développeur web ».")


# -------------------------------------------------------------- open routes
@app.get("/api/health")
def health():
    return services.health()


@app.get("/api/metrics")
def metrics():
    return METRICS


@app.post("/api/auth/register")
def register(request: Register, response: Response):
    try:
        user = auth.register(request.email, request.password, request.name, request.keep_cv)
    except auth.AuthError as error:
        raise HTTPException(error.status, str(error)) from None
    response.set_cookie(value=auth.open_session(user), **auth.cookie_settings())
    accounts.log("register", user)
    return auth.public(user)


@app.post("/api/auth/login")
def login(request: Login, response: Response):
    try:
        user = auth.authenticate(request.email, request.password)
    except auth.AuthError as error:
        raise HTTPException(error.status, str(error)) from None
    response.set_cookie(value=auth.open_session(user), **auth.cookie_settings())
    accounts.log("login", user)
    return auth.public(user)


@app.post("/api/auth/logout")
def logout(response: Response, og_session: Annotated[str | None, Cookie()] = None):
    auth.close_session(og_session)
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


# ------------------------------------------------------------ the account
class Forgot(BaseModel):
    email: str = Field(..., max_length=120)


class Reset(BaseModel):
    email: str = Field(..., max_length=120)
    code: str = Field(..., max_length=12)
    password: str = Field(..., max_length=200)


@app.post("/api/auth/forgot")
def forgot(request: Forgot):
    """Always the same answer: whether an account exists stays private."""
    try:
        auth.start_reset(request.email)
    except Exception:                                  # noqa: BLE001 - a mail failure must not reveal the account either
        logging.exception("password reset mail failed")
    return {"ok": True}


@app.post("/api/auth/reset")
def reset(request: Reset, response: Response):
    try:
        user = auth.finish_reset(request.email, request.code, request.password)
    except auth.AuthError as e:
        raise HTTPException(e.status, str(e)) from None
    accounts.log("auth", user, kind="password reset")
    response.set_cookie(value=auth.open_session(user), **auth.cookie_settings())
    return auth.public(user)


# ------------------------------------------------------------- sign in with Google
# OAuth 2.0 / OpenID Connect, authorisation-code flow: Google sends back a one-time code, the server
# trades it (with the client secret, never sent to the browser) for the student's verified address.
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
OAUTH_COOKIE = "og_oauth"


LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _base(request: Request) -> str:
    """The address the visitor sees. A public host (a tunnel, a proxy) is always reached over https,
    even when the proxy talks plain http to this server; local addresses stay as they are."""
    if os.environ.get("PUBLIC_URL"):
        return os.environ["PUBLIC_URL"].rstrip("/")
    base = str(request.base_url).rstrip("/")
    host = request.url.hostname or ""
    if base.startswith("http://") and host not in LOCAL_HOSTS and not host.endswith(".localhost"):
        base = "https://" + base[len("http://"):]
    return base


def _google_redirect(request: Request) -> str:
    return os.environ.get("GOOGLE_REDIRECT_URI") or _base(request) + "/api/auth/google/callback"


def _safe_next(path: str | None) -> str:
    """Only a page of this site (no //host, no scheme): the sign-in cannot send anyone elsewhere."""
    path = path or "/profil"
    return path if path.startswith("/") and not path.startswith("//") and "\\" not in path else "/profil"


@app.get("/api/auth/google/enabled")
def google_enabled():
    return {"enabled": bool(os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"))}


@app.get("/api/auth/google/start")
def google_start(request: Request, suite: str = "/profil"):
    from urllib.parse import urlencode
    client = os.environ.get("GOOGLE_CLIENT_ID")
    if not client:
        raise HTTPException(503, "La connexion avec Google n'est pas configurée.")
    state = secrets.token_urlsafe(24)
    url = GOOGLE_AUTH + "?" + urlencode({"client_id": client, "redirect_uri": _google_redirect(request), "response_type": "code",
                                         "scope": "openid email profile", "state": state, "prompt": "select_account"})
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(OAUTH_COOKIE, f"{state}|{_safe_next(suite)}", max_age=600, httponly=True, samesite="lax", path="/api/auth/google",
                        secure=os.environ.get("COOKIE_SECURE", "0") in ("1", "true", "yes"))
    return response


@app.get("/api/auth/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    import httpx
    saved = request.cookies.get(OAUTH_COOKIE, "")
    expected, _, next_page = saved.partition("|")
    fail = RedirectResponse("/connexion?google=echec", status_code=302)
    fail.delete_cookie(OAUTH_COOKIE, path="/api/auth/google")
    if error or not code or not expected or not secrets.compare_digest(state, expected):
        return fail                                    # refused on Google's side, or a forged / replayed request
    try:
        token = httpx.post(GOOGLE_TOKEN, timeout=15, data={
            "code": code, "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "redirect_uri": _google_redirect(request), "grant_type": "authorization_code"}).json()
        info = httpx.get(GOOGLE_USERINFO, timeout=15, headers={"Authorization": f"Bearer {token['access_token']}"}).json()
    except Exception:                                  # noqa: BLE001 - network or refused code: back to sign-in
        logging.exception("Google sign-in failed")
        return fail
    if not info.get("email") or not info.get("email_verified"):
        return fail
    user = auth.google_account(info["email"], info.get("name", ""), info.get("sub", ""))
    accounts.log("auth", user, kind="google")
    response = RedirectResponse(_safe_next(next_page), status_code=302)
    response.set_cookie(value=auth.open_session(user), **auth.cookie_settings())
    response.delete_cookie(OAUTH_COOKIE, path="/api/auth/google")
    return response


@app.get("/api/me")
def me(user: Me):
    return auth.public(user)


@app.get("/api/me/profile")
def my_profile(user: Me):
    return accounts.get_profile(user)


@app.put("/api/me/profile")
def save_my_profile(request: ProfileUpdate, user: Me):
    changes = request.model_dump(exclude_unset=True, exclude={"keep_cv"})
    return accounts.save_profile(user, changes, request.keep_cv)


class AccountUpdate(BaseModel):
    name: str = Field("", max_length=80)


class PasswordChange(BaseModel):
    current: str = Field("", max_length=200)
    new: str = Field(..., max_length=200)


@app.patch("/api/me")
def update_me(request: AccountUpdate, user: Me):
    return auth.public(accounts.rename(user, request.name))


@app.post("/api/me/password")
def change_my_password(request: PasswordChange, user: Me, og_session: Annotated[str | None, Cookie()] = None):
    """A new password; an account made with Google can add one. The other sessions are closed."""
    try:
        accounts.change_password(user, request.current, request.new, og_session)
    except auth.AuthError as error:
        raise HTTPException(error.status, str(error)) from None
    accounts.log("password", user)
    return {"ok": True}


@app.get("/api/me/photo")
def my_photo(user: Me):
    return {"photo": accounts.get_photo(user)}


@app.put("/api/me/photo")
async def set_my_photo(user: Me, file: UploadFile = File(...), everywhere: bool = Form(False)):
    """The profile photo (cropped square, light), put in the CVs that have none or the previous one."""
    from src.cv_pipeline.resume import photo_data_url
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "Photo trop lourde (10 Mo au plus).")
    try:
        photo = photo_data_url(data)
    except ValueError as problem:
        raise HTTPException(422, str(problem)) from None
    changed = accounts.set_photo(user, photo, everywhere)
    return {"photo": photo, "resumes_updated": changed}


@app.post("/api/me/photo/everywhere")
def photo_everywhere(user: Me):
    """The profile photo in every CV, a photo chosen for one CV included."""
    photo = accounts.get_photo(user)
    if not photo:
        raise HTTPException(409, "Ajoute d'abord une photo de profil.")
    return {"resumes_updated": accounts.set_photo(user, photo, everywhere=True)}


@app.delete("/api/me/photo")
def remove_my_photo(user: Me):
    return {"resumes_updated": accounts.remove_photo(user)}


@app.delete("/api/me")
def delete_me(user: Me, response: Response):
    """Delete the account and everything the platform holds about it."""
    accounts.delete_account(user["_id"])
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


# --------------------------------------------------------------- the work
@app.post("/api/cv/pdf")
async def cv_pdf(user: Me, file: UploadFile = File(...)):
    data = await file.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF trop lourd (10 Mo au plus).")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "Ce fichier n'est pas un PDF.")
    accounts.log("cv_upload", user)
    return services.read_pdf(data)


@app.post("/api/cv/objective")
def cv_objective(request: CvText, user: Me):
    """The objective sentence of a pasted CV (what internship, which job, when) and
    the job titles it lists -- the same reading as for a PDF, from the text."""
    return {"objective": services.objective(request.cv_text),
            "titles": services.titles_of(request.cv_text)}


@app.post("/api/occupations/match")
def match(request: MatchRequest, user: Me):
    accounts.log("occupations", user, count=len(request.experiences))
    return services.match_experiences(request.experiences, request.top_n,
                                      request.use_reranker, request.threshold)


@app.post("/api/occupations/resolve")
def resolve(request: ResolveRequest, user: Me):
    """What a typed target job resolves to, with alternatives, before anything runs on it."""
    return services.resolve_options(request.text)


@app.post("/api/skills")
def skills(request: SkillsRequest, user: Me):
    _need_cv(request.cv_text)
    _need_job(request.target_job, request.target_uri)
    accounts.log("skills", user, target_job=request.target_job)
    return jobs.start("skills", services.skills_report, request.cv_text, request.target_job,
                      request.target_uri, owner=str(user["_id"]))


@app.post("/api/advisor")
def advisor(request: AdvisorRequest, user: Me):
    _need_cv(request.cv_text)
    accounts.log("advisor", user)
    return jobs.start("advisor", services.ask_advisor, request.cv_text, request.question,
                      owner=str(user["_id"]))


@app.get("/api/v1/companies")
def company_base(user: Me, naf: str, departement: str = "", near: str = "", page: int = 1, per_page: int = 25):
    """Our own company API, over the SIRENE register extracted on Kaggle
    (kaggle_llm/sirene.ipynb): active establishments of 6 employees or more.

    naf -- NAF codes, comma-separated (62.01Z,62.02A); departement -- 21, 2A, 974...;
    near -- "lat,lon": nearest offices first. Same result shape as
    recherche-entreprises.api.gouv.fr, without its quota."""
    from src.cv_pipeline.company_base import SOURCE, default_base
    base = default_base()
    if not base.available():
        raise HTTPException(503, "Base SIRENE absente : lance kaggle_llm/sirene.ipynb sur Kaggle et range "
                                 "sirene_entreprises.parquet dans data/external/sirene/.")
    codes = [c.strip().upper() for c in naf.split(",") if c.strip()][:40]
    point = None
    if near:
        try:
            lat, lon = (float(x) for x in near.split(","))
            point = (lat, lon)
        except ValueError:
            raise HTTPException(422, "near doit être « latitude,longitude ».") from None
    results, pages = base.search(codes, departement.strip().upper() or None, max(page, 1),
                                 max(1, min(per_page, 100)), point)
    return {"results": results, "page": page, "total_pages": pages,
            "total_results": base.count(codes, departement.strip().upper() or None), "source": SOURCE}


class CompanyCatalogue(BaseModel):
    target_job: str = Field(..., min_length=2, max_length=120)
    target_uri: str | None = Field(None, max_length=200)
    departement: str = Field("", max_length=3)
    page: int = Field(1, ge=1, le=1000)
    per_page: int = Field(50, ge=10, le=100)
    level: int = Field(0, ge=0, le=3)                 # 0: every level
    query: str = Field("", max_length=80)             # words in the name, town or activity


@app.post("/api/companies/catalogue")
def company_catalogue(request: CompanyCatalogue, user: Me):
    """The full list for the student's field: at least 500 companies when France
    has them, each with its level (e-mail, site, register) and distance."""
    _need_job(request.target_job, request.target_uri)
    try:
        return services.company_catalogue(request.target_job, request.target_uri, request.departement or None,
                                          request.page, request.per_page, request.level, request.query)
    except services.NoJobGiven as problem:
        raise HTTPException(422, str(problem)) from None
    except RuntimeError as problem:
        raise HTTPException(503, str(problem)) from None


@app.get("/api/companies/freshness")
def company_freshness(user: Me):
    """How current the companies are: the register's date, the last nightly
    update, how many addresses the graph has verified."""
    from src.cv_pipeline.sirene_update import read_state
    state = read_state()
    levels = runtime.graph().company_levels() if runtime.graph().backend == "neo4j" else {}
    return {"base_date": state.get("base_date"), "updated_until": state.get("updated_until"),
            "last_run": state.get("last_run"), "last_error": state.get("last_error", ""),
            "last_changes": state.get("last_changes"), "last_recheck": state.get("last_recheck"), "verified": levels}


@app.post("/api/companies/{siren}/invalid")
def company_invalid(siren: str, user: Me):
    """A student's e-mail to this company bounced: the company is checked again now."""
    if not 4 <= len(siren) <= 60:
        raise HTTPException(422, "Entreprise inconnue.")
    graph = runtime.graph()
    if graph.backend != "neo4j" or not graph.flag_recheck(siren):
        raise HTTPException(404, "Entreprise inconnue.")
    accounts.log("companies", user, kind="adresse invalide", company=siren)
    return jobs.start("company_recheck", services.recheck_company, owner=str(user["_id"]))


@app.get("/api/companies/countries")
def company_countries():
    """The countries a search can target besides France (companies from Wikidata)."""
    from src.cv_pipeline.wikidata import COUNTRIES
    return [{"code": code, "name": name} for code, (_, name) in sorted(COUNTRIES.items(), key=lambda x: x[1][1])]


@app.post("/api/companies/add")
def add_company(request: CompanyAdd, user: Me):
    """A company the student knows: checked like the others, then in the graph
    for every student of the same field."""
    accounts.log("companies", user, kind="ajout", company=request.website[:80])
    return jobs.start("company_add", services.add_company, request.website, request.name,
                      request.country, request.target_job, request.target_uri, owner=str(user["_id"]))


@app.post("/api/companies/search")
def companies(request: CompanySearch, user: Me):
    _need_job(request.target_job, request.target_uri)
    accounts.log("companies", user, target_job=request.target_job, departement=request.departement)
    return jobs.start("companies", services.search_companies, request.target_job,
                      request.departement, request.cv_text, request.target_uri, user=user,
                      owner=str(user["_id"]))


@app.post("/api/offers/search")
def offers(request: OfferSearch, user: Me):
    _need_job(request.target_job, request.target_uri)
    accounts.log("offers", user, target_job=request.target_job, departement=request.departement)
    return jobs.start("offers", services.search_offers, request.target_job,
                      request.departement, request.target_uri, owner=str(user["_id"]))


@app.post("/api/companies/reset")
def companies_reset(user: Me):
    return services.reset_companies(user)


def _company_name(company: dict) -> str:
    """The name as the pages show it, not the raw registry spelling."""
    from src.cv_pipeline.companies import display_name
    return display_name(company.get("name") or "")


@app.post("/api/letters")
def letters(request: LetterRequest, user: Me):
    _need_cv(request.cv_text)
    if not request.company.get("email"):
        raise HTTPException(422, "Cette entreprise n'a pas d'adresse publiée.")
    accounts.log("letter", user, company=_company_name(request.company), target_job=request.target_job)
    return jobs.start("letter", services.write_letter, request.company, request.path,
                      request.target_job, request.cv_text, user.get("name") or "", owner=str(user["_id"]))


@app.get("/api/jobs/{job_id}")
def job(job_id: str, user: Me):
    found = jobs.get(job_id, owner=str(user["_id"]))
    if found is None:
        raise HTTPException(404, "Tâche inconnue ou expirée.")
    return found


# ------------------------------------------------------------ applications
@app.get("/api/applications")
def applications(user: Me):
    return services.applications(tracker_of(user))


@app.post("/api/applications")
def add_application(request: NewApplication, user: Me):
    if not any(request.company.get(k) for k in ("siren", "email", "website")):
        raise HTTPException(422, "Entreprise sans SIREN, adresse ni lien.")
    tracker = tracker_of(user)
    item = tracker.record(request.company, request.target_job, request.letter,
                          personalised=request.personalised)
    accounts.log("application", user, company=_company_name(request.company),
                 target_job=request.target_job, kind="personnalisée" if request.personalised else "standard")
    return services.application_view(item, tracker)


@app.post("/api/applications/{key}/interview")
def prepare_interview(key: str, request: CvText, user: Me):
    """Prepare the interview for one of the student's applications (from their CV and the company's site)."""
    _need_cv(request.cv_text)
    item = next((i for i in tracker_of(user).all() if i["id"] == key), None)
    if item is None:
        raise HTTPException(404, "Candidature inconnue.")
    accounts.log("advisor", user, kind="entretien", company=item.get("name", "")[:80])
    return jobs.start("interview", services.prepare_interview, item, request.cv_text, owner=str(user["_id"]))


@app.patch("/api/applications/{key}")
def change_application(key: str, request: StatusChange, user: Me):
    tracker = tracker_of(user)
    try:
        item = tracker.update(key, request.status, request.note)
    except KeyError:
        raise HTTPException(404, "Candidature inconnue.") from None
    accounts.log("status", user, status=request.status)
    return services.application_view(item, tracker)


@app.post("/api/applications/{key}/follow-up")
def follow_up(key: str, user: Me):
    tracker = tracker_of(user)
    if key not in tracker.items:
        raise HTTPException(404, "Candidature inconnue.")
    item = tracker.update(key, "relancée", "relance envoyée")
    accounts.log("follow_up", user)
    return services.application_view(item, tracker)


@app.delete("/api/applications/{key}")
def remove_application(key: str, user: Me):
    tracker_of(user).remove(key)
    return {"ok": True}


# --------------------------------------------------------------------- CVs
class ResumeBody(BaseModel):
    title: str | None = Field(None, max_length=120)
    target_job: str | None = Field(None, max_length=200)
    data: dict | None = None
    start: Literal["blank", "sample", "copy", "talk"] = "blank"
    copy_of: str | None = None


class ResumeData(BaseModel):
    data: dict


def _resume_id(resume_id: str) -> ObjectId:
    try:
        return ObjectId(resume_id)
    except (InvalidId, TypeError):
        raise HTTPException(404, "CV introuvable.") from None


def _resume_data(data: dict | None) -> dict:
    from src.cv_pipeline.resume import normalize
    photo = ((data or {}).get("header") or {}).get("photo") or ""
    if data is not None and len(str(data)) - len(str(photo)) > MAX_TEXT:
        raise HTTPException(413, "CV trop long.")
    return normalize(data)


@app.get("/api/resumes")
def resumes(user: Me):
    from src.cv_pipeline.resume import EXTRA_LABELS, LIMITS
    return {"resumes": accounts.list_resumes(user), "max": accounts.MAX_RESUMES,
            "limits": LIMITS, "extra_labels": EXTRA_LABELS}


@app.post("/api/resumes")
def create_resume(request: ResumeBody, user: Me):
    """A new CV: empty, from the example, or a copy of one of the student's CVs."""
    from src.cv_pipeline.resume import SAMPLE
    title, target, data = request.title, request.target_job or "", request.data
    if request.start == "copy":
        source = accounts.get_resume(user, _resume_id(request.copy_of or ""))
        if source is None:
            raise HTTPException(404, "CV introuvable.")
        data, target = source["data"], target or source["target_job"]
        title = title or f"{source['title']} (copie)"
    elif request.start == "sample":
        data = SAMPLE
    elif request.start in ("blank", "talk") and not data:
        # what the account already knows goes in the header
        data = {"header": {"full_name": user.get("name", ""), "email": user["email"]}}
    data = _resume_data(data)
    if not (data.get("header") or {}).get("photo"):     # a new CV starts with the profile photo, if any
        data.setdefault("header", {})["photo"] = accounts.get_photo(user)
    created = accounts.create_resume(user, (title or "Nouveau CV").strip(), data, target)
    if created is None:
        raise HTTPException(409, f"{accounts.MAX_RESUMES} CV au plus : supprimes-en un d'abord.")
    accounts.log("resume", user, kind=request.start)
    return created


@app.get("/api/resumes/{resume_id}")
def resume(resume_id: str, user: Me):
    found = accounts.get_resume(user, _resume_id(resume_id))
    if found is None:
        raise HTTPException(404, "CV introuvable.")
    return found


@app.put("/api/resumes/{resume_id}")
def save_resume(resume_id: str, request: ResumeBody, user: Me):
    changes = {"title": (request.title or "").strip() or None, "target_job": request.target_job,
               "data": _resume_data(request.data) if request.data is not None else None}
    saved = accounts.save_resume(user, _resume_id(resume_id), changes)
    if saved is None:
        raise HTTPException(404, "CV introuvable.")
    return saved


@app.delete("/api/resumes/{resume_id}")
def delete_resume(resume_id: str, user: Me):
    if not accounts.delete_resume(user, _resume_id(resume_id)):
        raise HTTPException(404, "CV introuvable.")
    return {"ok": True}


class ResumeImport(BaseModel):
    text: str | None = Field(None, max_length=MAX_TEXT)
    username: str | None = Field(None, max_length=40)
    base: dict | None = None                      # the CV being edited, to add to




@app.post("/api/resumes/import/text")
def import_resume_text(request: ResumeImport, user: Me):
    """An existing CV (text of a PDF, or pasted) sorted into the sections."""
    _need_cv(request.text)
    accounts.log("resume", user, kind="import texte")
    return jobs.start("resume_import", services.import_resume, "text", request.text,
                      _resume_data(request.base) if request.base else None, owner=str(user["_id"]))


@app.post("/api/resumes/import/github")
def import_resume_github(request: ResumeImport, user: Me):
    if not (request.username or "").strip():
        raise HTTPException(422, "Indique ton nom d'utilisateur GitHub.")
    accounts.log("resume", user, kind="import GitHub")
    return jobs.start("resume_import", services.import_resume, "github", request.username,
                      _resume_data(request.base) if request.base else None, owner=str(user["_id"]))


@app.post("/api/resumes/import/mix")
async def import_resume_mix(user: Me, pdfs: list[UploadFile] = File(default=[]),
                            github: str = Form("", max_length=40), text: str = Form("", max_length=MAX_TEXT)):
    """One CV from several sources at once: CVs in PDF (the student's own, or the
    one Indeed or Europass lets them download), their GitHub, pasted text.
    Nothing is fetched that the student did not hand over."""
    files = []
    for upload in pdfs[:5]:
        data = await upload.read(MAX_PDF_BYTES + 1)
        if len(data) > MAX_PDF_BYTES:
            raise HTTPException(413, f"{upload.filename} : PDF trop lourd (10 Mo au plus).")
        if not data.startswith(b"%PDF"):
            raise HTTPException(415, f"{upload.filename} n'est pas un PDF.")
        files.append(((upload.filename or "CV").rsplit(".", 1)[0], data))
    if not (files or github.strip() or text.strip()):
        raise HTTPException(422, "Ajoute au moins une source.")
    accounts.log("resume", user, kind="import mixte", count=len(files) + bool(github.strip()) + bool(text.strip()))
    return jobs.start("resume_import", services.import_mix, files, text, github, owner=str(user["_id"]))


MAX_PHOTO_BYTES = 8 * 1024 * 1024


@app.post("/api/resumes/photo")
async def resume_photo(user: Me, file: UploadFile = File(...)):
    """An optional photo for the CV header, returned cropped square and light;
    the page puts it in the CV, saving it is the student's choice."""
    from src.cv_pipeline.resume import photo_data_url
    data = await file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "Photo trop lourde (8 Mo au plus).")
    try:
        return {"photo": photo_data_url(data)}
    except ValueError as problem:
        raise HTTPException(415, str(problem)) from None


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=4000)


class SiteHelp(BaseModel):
    question: str = Field(..., min_length=2, max_length=1000)
    history: list[ChatMessage] = Field(default=[], max_length=20)
    page: str = Field("", max_length=200)
    has_cv: bool = False
    target_job: str = Field("", max_length=200)


@app.post("/api/help")
def site_help(request: SiteHelp, user: Me):
    """The site assistant on every page: where to go and what to click."""
    accounts.log("help", user, kind=request.page[:60])
    state = {"page": "/" + request.page.strip("/").split("/")[0], "has_cv": request.has_cv,
             "target_job": request.target_job, "resumes": len(accounts.list_resumes(user))}
    return jobs.start("site_help", services.site_help, request.question,
                      [m.model_dump() for m in request.history], state, owner=str(user["_id"]))


class ChatFile(BaseModel):
    name: str = Field(..., max_length=200)
    text: str = Field(..., max_length=20_000)


class ResumeChat(BaseModel):
    data: dict
    history: list[ChatMessage] = Field(..., min_length=1, max_length=30)
    target_job: str = Field("", max_length=200)
    graph: dict | None = None                     # the context the first turn computed
    resume_id: str = Field("", max_length=40)     # this CV: the others make the reserve
    files: list[ChatFile] = Field(default=[], max_length=6)   # what the student attached, read as text


@app.post("/api/resumes/read-file")
async def read_resume_file(user: Me, file: UploadFile = File(...)):
    """A file the student gives the CV assistant (photo, PDF, slides, Word, Excel, text),
    returned as text: it becomes a source for the chat, nothing is stored."""
    from fastapi.concurrency import run_in_threadpool
    from src.cv_pipeline import file_text
    data = await file.read(file_text.MAX_BYTES + 1)
    try:
        out = await run_in_threadpool(file_text.read, file.filename or "fichier", data)
    except file_text.Unreadable as problem:
        raise HTTPException(415, str(problem)) from None
    accounts.log("resume", user, kind="fichier " + out["kind"])
    return out


@app.post("/api/resumes/chat")
def resume_chat(request: ResumeChat, user: Me):
    """One turn of the CV chat. The proposal comes back applied to a copy of the
    CV; the student accepts or ignores it, nothing is saved here."""
    if request.history[-1].role != "user" or not request.history[-1].content.strip():
        raise HTTPException(422, "Écris ce que tu veux changer.")
    accounts.log("resume", user, kind="chat", target_job=request.target_job)
    try:
        current = ObjectId(request.resume_id) if request.resume_id else None
    except InvalidId:
        current = None
    others = accounts.other_resumes(user, current)
    return jobs.start("resume_chat", services.resume_chat, _resume_data(request.data),
                      [m.model_dump() for m in request.history], request.target_job, request.graph, others,
                      [f.model_dump() for f in request.files], owner=str(user["_id"]))


class ResumeReview(BaseModel):
    data: dict
    target_job: str = Field("", max_length=200)


class ReviewAccept(BaseModel):
    data: dict
    operations: list[dict] = Field(..., max_length=30)


@app.post("/api/resumes/review")
def resume_review(request: ResumeReview, user: Me):
    """The CV read line by line: suggestions (each one checked) and questions, nothing applied."""
    accounts.log("resume", user, kind="review", target_job=request.target_job)
    return jobs.start("resume_review", services.resume_review, _resume_data(request.data), request.target_job,
                      owner=str(user["_id"]))


@app.post("/api/resumes/review/accept")
def resume_review_accept(request: ReviewAccept, user: Me):
    """The suggestions the student kept, applied together on the CV they were written for."""
    from src.cv_pipeline.resume import check
    from src.cv_pipeline.resume_review import accept
    data = accept(_resume_data(request.data), request.operations)
    return {"data": data, "issues": check(data)}


@app.post("/api/resumes/render")
def render_resume(request: ResumeData, user: Me):
    """The PDF of what is on screen (saved or not) and the format controller's report."""
    import base64

    from src.cv_pipeline.resume import render_all
    data = _resume_data(request.data)
    try:
        out = render_all(data)
    except Exception as problem:                     # noqa: BLE001 - reported to the page
        raise HTTPException(422, f"Mise en page impossible : {problem}") from None
    return {"pdf": base64.b64encode(out["pdf"]).decode("ascii"), "pages": out["pages"],
            "issues": out["issues"], "spacing": out["spacing"],
            "images": [base64.b64encode(png).decode("ascii") for png in out["images"]]}


@app.post("/api/feedback")
def feedback(request: Feedback, user: Me):
    from src.cv_pipeline.feedback import record
    record(request.tab, request.useful, request.comment, request.context)
    accounts.log("feedback", user, tab=request.tab, useful=request.useful)
    return {"ok": True}


# ------------------------------------------------------------------- admin
@app.get("/api/admin/overview")
def admin_overview(admin: Admin, days: int = 30):
    out = accounts.overview(max(7, min(days, 180)))
    out["platform"] = services.health()
    return out


@app.get("/api/admin/events")
def admin_events(admin: Admin, limit: int = 60):
    return {"events": accounts.recent_events(max(1, min(limit, 300)))}


def _object_id(user_id: str) -> ObjectId:
    try:
        return ObjectId(user_id)
    except (InvalidId, TypeError):
        raise HTTPException(404, "Compte inconnu.") from None


@app.patch("/api/admin/users/{user_id}")
def admin_set_role(user_id: str, request: RoleChange, admin: Admin):
    from backend.db import database
    target = _object_id(user_id)
    if target == admin["_id"] and request.role != "admin":
        raise HTTPException(422, "Tu ne peux pas retirer ton propre rôle d'administrateur.")
    if database().users.update_one({"_id": target}, {"$set": {"role": request.role}}).matched_count == 0:
        raise HTTPException(404, "Compte inconnu.")
    return {"ok": True}


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: str, admin: Admin):
    target = _object_id(user_id)
    if target == admin["_id"]:
        raise HTTPException(422, "Supprime ton propre compte depuis ton profil.")
    accounts.delete_account(target)
    return {"ok": True}


# ---------------------------------------------------------------- the mailbox (Messagerie)
# The student connects their own mailbox (Google, Microsoft, or any IMAP/SMTP one): spontaneous applications
# leave from their address, and the Messagerie shows only the conversations of those applications.
class MailImap(BaseModel):
    address: str = Field(..., max_length=160)
    password: str = Field(..., max_length=300)
    imap_host: str = Field("", max_length=160)
    smtp_host: str = Field("", max_length=160)
    smtp_port: int = 0


class MailSend(BaseModel):
    company: dict
    target_job: str = Field(..., min_length=2, max_length=120)
    subject: str = Field(..., min_length=2, max_length=300)
    body: str = Field(..., min_length=10, max_length=12000)
    resume_id: str = Field("", max_length=40)
    personalised: bool = False


class MailReply(BaseModel):
    body: str = Field(..., min_length=2, max_length=12000)
    follow_up: bool = False


class MailAssist(BaseModel):
    mode: Literal["complete", "fix"]
    text: str = Field(..., max_length=12000)
    company: str = Field("", max_length=200)
    target_job: str = Field("", max_length=200)
    cv_text: str = Field("", max_length=MAX_TEXT)
    context: str = Field("", max_length=12000)       # the message being answered, if any


class MailTriage(BaseModel):
    text: str = Field(..., min_length=2, max_length=12000)


MAIL_PROVIDERS = {"google": "gmail", "microsoft": "outlook"}
MAIL_COOKIE = "og_mail"


def _mail_error(e):
    raise HTTPException(getattr(e, "status", 400), str(e)) from None


@app.get("/api/mail/status")
def mail_status(user: Me):
    from backend import mailbox
    return mailbox.status(user["_id"])


@app.get("/api/mail/{provider}/start")
def mail_start(provider: str, request: Request, user: Me):
    from backend import mailbox
    kind = MAIL_PROVIDERS.get(provider)
    if not kind or not mailbox.providers()[kind]:
        raise HTTPException(404, "Ce fournisseur n'est pas configuré sur la plateforme.")
    state = secrets.token_urlsafe(24)
    redirect = _base(request) + f"/api/mail/{provider}/callback"
    response = RedirectResponse(mailbox.oauth_url(kind, redirect, state, user["email"]), status_code=302)
    response.set_cookie(MAIL_COOKIE, state, max_age=600, httponly=True, samesite="lax", path="/api/mail",
                        secure=os.environ.get("COOKIE_SECURE", "0") in ("1", "true", "yes"))
    return response


@app.get("/api/mail/{provider}/callback")
def mail_callback(provider: str, request: Request, user: Me, code: str = "", state: str = "", error: str = ""):
    from backend import mailbox
    kind = MAIL_PROVIDERS.get(provider)
    expected = request.cookies.get(MAIL_COOKIE, "")
    target = "/messagerie?connexion=echec"
    if kind and code and expected and secrets.compare_digest(state, expected) and not error:
        try:
            mailbox.oauth_finish(user["_id"], kind, code, _base(request) + f"/api/mail/{provider}/callback")
            accounts.log("mail", user, kind=f"connect {kind}")
            target = "/messagerie?connexion=ok"
        except Exception:                                # noqa: BLE001 - refused scope, network: back to the page
            logging.exception("mailbox connection failed")
    response = RedirectResponse(target, status_code=302)
    response.delete_cookie(MAIL_COOKIE, path="/api/mail")
    return response


@app.post("/api/mail/imap")
def mail_imap(request: MailImap, user: Me):
    from backend import mailbox
    try:
        mailbox.imap_connect(user["_id"], request.address.strip(), request.password, request.imap_host.strip(),
                             request.smtp_host.strip(), request.smtp_port)
    except mailbox.MailError as e:
        _mail_error(e)
    accounts.log("mail", user, kind="connect imap")
    return mailbox.status(user["_id"])


@app.post("/api/mail/disconnect")
def mail_disconnect(user: Me):
    from backend import mailbox
    mailbox.disconnect(user["_id"])
    return mailbox.status(user["_id"])


@app.post("/api/mail/send")
def mail_send(request: MailSend, user: Me):
    """A spontaneous application from the student's own mailbox, the chosen CV as a PDF; tracked at once."""
    from datetime import datetime, timezone
    from backend import mailbox
    to = str(request.company.get("email") or "").strip()
    if "@" not in to:
        raise HTTPException(422, "Cette entreprise n'a pas d'adresse e-mail publiée.")
    attachments = []
    if request.resume_id:
        try:
            resume = accounts.get_resume(user, ObjectId(request.resume_id))
        except InvalidId:
            resume = None
        if resume:
            from src.cv_pipeline.resume import render_all
            name = re.sub(r"[^\w .-]+", "", (resume["data"].get("header") or {}).get("full_name") or "CV").strip() or "CV"
            attachments.append((f"CV - {name}.pdf", render_all(resume["data"])["pdf"], "application/pdf"))
    try:
        sent = mailbox.send(user["_id"], user.get("name") or "", to, request.subject, request.body, attachments)
    except mailbox.MailError as e:
        _mail_error(e)
    tracker = tracker_of(user)
    item = tracker.record(request.company, request.target_job, request.body, personalised=request.personalised)
    item["mail"] = {**sent, "subject": request.subject, "to": to, "cv": bool(attachments),
                    "at": datetime.now(timezone.utc).isoformat()}
    tracker.save()
    accounts.log("application", user, kind="sent from the mailbox", personalised=request.personalised)
    return services.application_view(item, tracker)


def _mail_inbox(report, user_id, items: list) -> dict:
    """Each application with its conversation: the thread it was sent in, and what the company sent outside it."""
    from backend import mailbox
    report({"step": "Lecture des conversations de tes candidatures"})
    out = []
    for item in items:
        mail = item.get("mail") or {}
        messages = []
        if mail.get("thread"):
            try:
                messages = mailbox.thread(user_id, mail["thread"])
            except mailbox.MailError:
                messages = []
        out.append({"application": item, "messages": messages})
    report({"step": "Recherche des réponses des entreprises"})
    try:
        loose = mailbox.from_companies(user_id, [i.get("email", "") for i in items])
    except mailbox.MailError:
        loose = []
    for m in loose:
        sender = re.search(r"[\w.+-]+@([\w-]+\.[\w.-]+)", m.get("from", ""))
        if not sender:
            continue
        for row in out:
            email_addr = (row["application"].get("email") or "").lower()
            known = {x.get("message_id") for x in row["messages"]}
            same = sender.group(0).lower() == email_addr or (email_addr.endswith("@" + sender.group(1).lower()))
            if same and m.get("message_id") not in known and m.get("thread") != (row["application"].get("mail") or {}).get("thread"):
                row["messages"].append({**m, "loose": True})
    for row in out:
        row["messages"].sort(key=lambda x: x.get("date", ""))
        theirs = [x for x in row["messages"] if not x.get("mine")]
        row["replied"] = bool(theirs)
        row["unread"] = any(x.get("unread") for x in theirs)
        last = row["messages"][-1] if row["messages"] else None
        row["last"] = last["date"] if last else row["application"].get("sent", "")
    out.sort(key=lambda r: r["last"], reverse=True)
    return {"threads": out}


@app.post("/api/mail/inbox")
def mail_inbox(user: Me):
    from backend import mailbox
    if not mailbox.status(user["_id"])["connected"]:
        raise HTTPException(409, "Connecte d'abord ta boîte mail.")
    items = [services.application_view(i, tracker_of(user)) for i in tracker_of(user).all()]
    return jobs.start("mail_inbox", _mail_inbox, user["_id"], items, owner=str(user["_id"]))


@app.get("/api/mail/message/{ref:path}")
def mail_message(ref: str, user: Me):
    from backend import mailbox
    try:
        return mailbox.message(user["_id"], ref)
    except mailbox.MailError as e:
        _mail_error(e)


@app.post("/api/mail/reply/{key}")
def mail_reply(key: str, request: MailReply, user: Me):
    from backend import mailbox
    tracker = tracker_of(user)
    item = tracker.items.get(key)
    if not item or "@" not in (item.get("email") or ""):
        raise HTTPException(404, "Candidature inconnue.")
    mail = item.get("mail") or {}
    subject = mail.get("subject") or f"Candidature spontanée — {item.get('target_job', '')}"
    try:
        sent = mailbox.send(user["_id"], user.get("name") or "", item["email"], subject if subject.lower().startswith("re:") else "Re: " + subject,
                            request.body, thread=mail.get("thread", ""), reply_to=mail.get("message_id", ""))
    except mailbox.MailError as e:
        _mail_error(e)
    if not mail.get("thread"):
        item["mail"] = {**sent, "subject": subject, "to": item["email"]}
    item = tracker.update(key, "relancée", "relance envoyée depuis la messagerie") if request.follow_up else item
    tracker.save()
    return services.application_view(item, tracker)


def _assist(report, mode: str, text: str, company: str, target_job: str, cv_text: str, context: str = ""):
    from src.cv_pipeline import mail_ai
    from src.cv_pipeline.reasoner import Reasoner
    reasoner = Reasoner()
    if mode == "complete":
        return {"continuation": mail_ai.complete(reasoner, text, cv_text, company, target_job, context)}
    report({"step": "Relecture de ton e-mail"})
    return {"fixes": mail_ai.fix(reasoner, text, cv_text, company, target_job, context)}


@app.post("/api/mail/assist")
def mail_assist(request: MailAssist, user: Me):
    return jobs.start("mail_assist", _assist, request.mode, request.text, request.company, request.target_job,
                      request.cv_text, request.context, owner=str(user["_id"]))


def _triage(report, user, key: str, text: str):
    from datetime import datetime, timezone
    from src.cv_pipeline import mail_ai
    from src.cv_pipeline.reasoner import Reasoner
    report({"step": "Lecture de la réponse de l'entreprise"})
    tracker = tracker_of(user)
    item = tracker.items.get(key) or {}
    result = mail_ai.triage(Reasoner(), text, item.get("name", ""), item.get("target_job", ""), user.get("name") or "")
    if key in tracker.items:
        tracker.items[key]["triage"] = {**result, "at": datetime.now(timezone.utc).isoformat()}
        tracker.save()
    return result


@app.post("/api/mail/triage/{key}")
def mail_triage(key: str, request: MailTriage, user: Me):
    if key not in tracker_of(user).items:
        raise HTTPException(404, "Candidature inconnue.")
    return jobs.start("mail_triage", _triage, user, key, request.text, owner=str(user["_id"]))


# ---------------------------------------------------------------- frontend
if FRONTEND.exists():
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        candidate = (FRONTEND / path).resolve()
        if path and candidate.is_file() and FRONTEND in candidate.parents and candidate.name != "index.html":
            # build files carry a hash in their name (main-2AEL7KR2.js): a new build has new names
            immutable = any(ch.isdigit() for ch in candidate.stem) and "-" in candidate.stem
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if immutable else None
            return FileResponse(candidate, headers=headers)
        # the page itself is checked at every visit, so a new build is picked up at once
        return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})   # Angular routes
