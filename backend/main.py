"""FastAPI application: the API under /api, and the Angular build at /.

    python -m backend                      # http://127.0.0.1:8000
    uvicorn backend.main:app --reload      # during development

Short answers (health, matching an experience, the tracker) are plain
requests. Long ones (company search, letters, skills with deduction, the
advisor) start a job and return its id at once; GET /api/jobs/{id} gives the
progress and then the result (see jobs.py).

Personal data: an uploaded CV is read and deleted in the same request; the
CV text is never written to disk by the API. The application tracker and the
feedback live in data/platform/, which git ignores.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend import runtime, services
from backend.jobs import jobs
from backend.metrics import METRICS

FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "dist" / "frontend" / "browser"
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_TEXT = 40_000


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.environ.get("WARM_UP", "1") not in ("0", "false", "no"):
        runtime.warm_up()
    yield


app = FastAPI(title="Orientation GraphRAG", version="1.0.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(CORSMiddleware,
                   allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:4200").split(","),
                   allow_methods=["*"], allow_headers=["*"])


# ------------------------------------------------------------------ requests
class CvText(BaseModel):
    cv_text: str = Field("", max_length=MAX_TEXT)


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


def _need_cv(text: str):
    if not (text or "").strip():
        raise HTTPException(422, "Il faut un CV : importe-le ou colle son texte dans Mon profil.")


# -------------------------------------------------------------------- routes
@app.get("/api/health")
def health():
    return services.health()


@app.get("/api/metrics")
def metrics():
    return METRICS


@app.post("/api/cv/pdf")
async def cv_pdf(file: UploadFile = File(...)):
    data = await file.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF trop lourd (10 Mo au plus).")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "Ce fichier n'est pas un PDF.")
    return services.read_pdf(data)


@app.post("/api/cv/objective")
def cv_objective(request: CvText):
    """The objective sentence of a pasted CV: what internship, which job, when."""
    return {"objective": services.objective(request.cv_text)}


@app.post("/api/occupations/match")
def match(request: MatchRequest):
    return services.match_experiences(request.experiences, request.top_n,
                                      request.use_reranker, request.threshold)


@app.post("/api/occupations/resolve")
def resolve(request: ResolveRequest):
    """What a typed target job resolves to, with alternatives, before anything runs on it."""
    return services.resolve_options(request.text)


def _need_job(text: str, uri: str | None):
    """Refuse at once a target that names no job, instead of a failed job later."""
    from src.cv_pipeline.match import clean_title
    if not uri and (text or "").strip() and not clean_title(text):
        raise HTTPException(422, f"« {text} » ne dit pas quel métier : indique-le, par exemple "
                                 "« data scientist » ou « stage développeur web ».")


@app.post("/api/skills")
def skills(request: SkillsRequest):
    _need_cv(request.cv_text)
    _need_job(request.target_job, request.target_uri)
    return jobs.start("skills", services.skills_report, request.cv_text, request.target_job,
                      request.target_uri)


@app.post("/api/advisor")
def advisor(request: AdvisorRequest):
    _need_cv(request.cv_text)
    return jobs.start("advisor", services.ask_advisor, request.cv_text, request.question)


@app.post("/api/companies/search")
def companies(request: CompanySearch):
    _need_job(request.target_job, request.target_uri)
    return jobs.start("companies", services.search_companies, request.target_job,
                      request.departement, request.cv_text, request.target_uri)


class OfferSearch(BaseModel):
    target_job: str = Field(..., min_length=2, max_length=120)
    target_uri: str | None = Field(None, max_length=200)
    departement: str = Field("", max_length=3)


@app.post("/api/offers/search")
def offers(request: OfferSearch):
    _need_job(request.target_job, request.target_uri)
    return jobs.start("offers", services.search_offers, request.target_job,
                      request.departement, request.target_uri)


@app.post("/api/companies/reset")
def companies_reset():
    return services.reset_companies()


@app.post("/api/letters")
def letters(request: LetterRequest):
    _need_cv(request.cv_text)
    if not request.company.get("email"):
        raise HTTPException(422, "Cette entreprise n'a pas d'adresse publiée.")
    return jobs.start("letter", services.write_letter, request.company, request.path,
                      request.target_job, request.cv_text)


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    found = jobs.get(job_id)
    if found is None:
        raise HTTPException(404, "Tâche inconnue ou expirée.")
    return found


@app.get("/api/applications")
def applications():
    return services.applications()


@app.post("/api/applications")
def add_application(request: NewApplication):
    if not any(request.company.get(k) for k in ("siren", "email", "website")):
        raise HTTPException(422, "Entreprise sans SIREN, adresse ni lien.")
    item = runtime.tracker().record(request.company, request.target_job, request.letter,
                                    personalised=request.personalised)
    return services.application_view(item)


@app.patch("/api/applications/{key}")
def change_application(key: str, request: StatusChange):
    try:
        item = runtime.tracker().update(key, request.status, request.note)
    except KeyError:
        raise HTTPException(404, "Candidature inconnue.") from None
    return services.application_view(item)


@app.post("/api/applications/{key}/follow-up")
def follow_up(key: str):
    if key not in runtime.tracker().items:
        raise HTTPException(404, "Candidature inconnue.")
    item = runtime.tracker().update(key, "relancée", "relance envoyée")
    return services.application_view(item)


@app.delete("/api/applications/{key}")
def remove_application(key: str):
    runtime.tracker().remove(key)
    return {"ok": True}


@app.post("/api/feedback")
def feedback(request: Feedback):
    from src.cv_pipeline.feedback import record
    record(request.tab, request.useful, request.comment, request.context)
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
