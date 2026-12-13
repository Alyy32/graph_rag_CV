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

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend import accounts, auth, linkedin, runtime, services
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


@app.get("/api/auth/providers")
def auth_providers():
    """Which outside sign-ins are set up (the buttons the sign-in page shows)."""
    return {"linkedin": linkedin.enabled()}


def _safe_next(path: str | None) -> str:
    path = (path or "").strip()
    return path if path.startswith("/") and not path.startswith("//") and "\\" not in path else "/profil"


@app.get("/api/auth/linkedin")
def linkedin_start(suite: str = "/profil"):
    """To LinkedIn's own sign-in page; the state cookie proves the answer is for this browser."""
    if not linkedin.enabled():
        raise HTTPException(404, "La connexion avec LinkedIn n'est pas configurée.")
    state = linkedin.new_state()
    response = RedirectResponse(linkedin.authorize_url(state), status_code=302)
    response.set_cookie(linkedin.STATE_COOKIE, f"{state}|{_safe_next(suite)}", httponly=True, samesite="lax",
                        path="/api/auth/linkedin", max_age=linkedin.STATE_SECONDS,
                        secure=auth.cookie_settings()["secure"])
    return response


@app.get("/api/auth/linkedin/callback")
def linkedin_callback(code: str = "", state: str = "", error: str = "",
                      og_linkedin_state: Annotated[str | None, Cookie()] = None):
    """LinkedIn's answer: checked against the state cookie, then the account is opened."""
    expected, _, target = (og_linkedin_state or "").partition("|")
    failed = RedirectResponse("/connexion?erreur=linkedin", status_code=302)
    failed.delete_cookie(linkedin.STATE_COOKIE, path="/api/auth/linkedin")
    if error or not code or not expected or not secrets_equal(state, expected):
        return failed
    try:
        info = linkedin.profile(code)
        user, created = linkedin.account_for(info, linkedin.photo_of(info.get("picture", "")))
    except Exception:                                    # noqa: BLE001 - the student sees a message, not a trace
        import logging
        logging.exception("LinkedIn sign-in failed")
        return failed
    response = RedirectResponse(_safe_next(target), status_code=302)
    response.delete_cookie(linkedin.STATE_COOKIE, path="/api/auth/linkedin")
    response.set_cookie(value=auth.open_session(user), **auth.cookie_settings())
    accounts.log("register" if created else "login", user, kind="LinkedIn")
    return response


def secrets_equal(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest(a.encode(), b.encode())


@app.get("/api/me/photo")
def my_photo(user: Me):
    """The photo the account got from LinkedIn ('' when none), for the CV header."""
    return {"photo": user.get("photo", ""), "full_name": user.get("full_name", "")}


@app.post("/api/auth/logout")
def logout(response: Response, og_session: Annotated[str | None, Cookie()] = None):
    auth.close_session(og_session)
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


# ------------------------------------------------------------ the account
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
                      request.target_job, request.cv_text, owner=str(user["_id"]))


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
        # what the account already knows goes in the header (LinkedIn: name and photo)
        data = {"header": {"full_name": user.get("full_name") or user.get("name", ""), "email": user["email"],
                           "photo": user.get("photo", "")}}
    created = accounts.create_resume(user, (title or "Nouveau CV").strip(), _resume_data(data), target)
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


MAX_ZIP_BYTES = 30 * 1024 * 1024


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


@app.post("/api/resumes/import/linkedin")
async def import_resume_linkedin(user: Me, file: UploadFile = File(...)):
    """The student's own LinkedIn data export (ZIP), never a scraped profile."""
    data = await file.read(MAX_ZIP_BYTES + 1)
    if len(data) > MAX_ZIP_BYTES:
        raise HTTPException(413, "Archive trop lourde (30 Mo au plus).")
    if not data.startswith(b"PK"):
        raise HTTPException(415, "Ce fichier n'est pas une archive ZIP.")
    accounts.log("resume", user, kind="import LinkedIn")
    return jobs.start("resume_import", services.import_resume, "linkedin", data, owner=str(user["_id"]))


@app.post("/api/resumes/import/mix")
async def import_resume_mix(user: Me, pdfs: list[UploadFile] = File(default=[]),
                            linkedin: UploadFile | None = File(None),
                            github: str = Form("", max_length=40), text: str = Form("", max_length=MAX_TEXT)):
    """One CV from several sources at once: CVs in PDF (the student's own, or the
    one Indeed or Europass lets them download), their LinkedIn export, their
    GitHub, pasted text. Nothing is fetched that the student did not hand over."""
    files = []
    for upload in pdfs[:5]:
        data = await upload.read(MAX_PDF_BYTES + 1)
        if len(data) > MAX_PDF_BYTES:
            raise HTTPException(413, f"{upload.filename} : PDF trop lourd (10 Mo au plus).")
        if not data.startswith(b"%PDF"):
            raise HTTPException(415, f"{upload.filename} n'est pas un PDF.")
        files.append(((upload.filename or "CV").rsplit(".", 1)[0], data))
    archive = None
    if linkedin is not None and linkedin.filename:
        archive = await linkedin.read(MAX_ZIP_BYTES + 1)
        if len(archive) > MAX_ZIP_BYTES:
            raise HTTPException(413, "Fichier LinkedIn trop lourd (30 Mo au plus).")
        if archive.startswith(b"%PDF"):
            # the profile PDF ("Plus" -> "Enregistrer au format PDF"): read like any CV
            files.append(("LinkedIn (profil PDF)", archive))
            archive = None
        elif not archive.startswith(b"PK"):
            raise HTTPException(415, "Pour LinkedIn, ajoute le PDF de ton profil (Plus → Enregistrer au format PDF) "
                                     "ou l'archive ZIP de tes données.")
    if not (files or archive or github.strip() or text.strip()):
        raise HTTPException(422, "Ajoute au moins une source.")
    accounts.log("resume", user, kind="import mixte", count=len(files) + bool(archive) + bool(github.strip())
                 + bool(text.strip()))
    return jobs.start("resume_import", services.import_mix, files, text, archive, github,
                      owner=str(user["_id"]))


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


class ResumeChat(BaseModel):
    data: dict
    history: list[ChatMessage] = Field(..., min_length=1, max_length=30)
    target_job: str = Field("", max_length=200)
    graph: dict | None = None                     # the context the first turn computed
    resume_id: str = Field("", max_length=40)     # this CV: the others make the reserve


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
                      owner=str(user["_id"]))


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


# ---------------------------------------------------------------- frontend
if FRONTEND.exists():
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        candidate = (FRONTEND / path).resolve()
        if path and candidate.is_file() and FRONTEND in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(FRONTEND / "index.html")       # Angular routes
