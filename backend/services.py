"""What each endpoint does, as plain functions returning JSON-ready dicts.

Kept apart from the HTTP layer (main.py) so the logic can be tested and
reused without a server. Labels are shown in French from ESCO's own French
labels; the models keep working on the English ones they were trained on.
"""
from __future__ import annotations

import logging
import re
import os
import tempfile
import threading
import time
from pathlib import Path

from backend import runtime
from backend.runtime import GPU, occupation_fr, skill_fr

_prefetch: threading.Thread | None = None


# ------------------------------------------------------------------- health
def health() -> dict:
    from src.cv_pipeline.reasoner import MODEL, Reasoner, is_remote
    try:
        stats = runtime.light_graph().stats()
    except Exception as problem:                         # noqa: BLE001 - reported
        stats = {"backend": "indisponible", "reason": f"{type(problem).__name__}"}
    companies = 0
    if stats.get("backend") == "neo4j":
        try:
            companies = runtime.light_graph()._run(
                "MATCH (c:Company) RETURN count(c) AS n")[0]["n"]
        except Exception:                                # noqa: BLE001 - count is optional
            companies = 0
    return {"graph": {"backend": stats.get("backend"),
                      "occupations": stats.get("occupations", 0),
                      "skills": stats.get("skills", 0),
                      "relations": stats.get("relations", 0),
                      "companies": companies},
            "model": {"name": MODEL, "available": Reasoner().available(),
                      "remote": is_remote(Reasoner().url)},
            "models_loaded": runtime.state["ready"], "loading": runtime.state["loading"],
            "error": runtime.state["error"]}


# ---------------------------------------------------------------------- CV
def read_pdf(data: bytes) -> dict:
    """Text and job titles of an uploaded PDF. The file is deleted at once:
    CVs are never kept (personal data)."""
    from src.cv_pipeline.cv_parser import parse_cv, pdf_text
    handle, name = tempfile.mkstemp(suffix=".pdf")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        try:
            text = pdf_text(name)
        except Exception:                                # noqa: BLE001 - reported as empty
            text = ""
        titles, note = parse_cv(name)
    finally:
        Path(name).unlink(missing_ok=True)
    return {"text": text, "titles": titles[:25], "note": note, "objective": objective(text)}


def titles_of(text: str) -> list[str]:
    """Job titles of a pasted CV, read as the PDF path reads them."""
    from src.cv_pipeline.cv_parser import detect_experiences
    try:
        return detect_experiences(text or "")[:25]
    except Exception:                                    # noqa: BLE001 - titles are optional
        return []


def objective(text: str) -> dict | None:
    """The internship the CV says the student is looking for (see objective.py)."""
    from src.cv_pipeline.objective import find_objective
    found = find_objective(text)
    return found.as_dict() if found else None


# ------------------------------------------------------------- occupations
def match_experiences(lines: list[str], top_n: int = 5, use_reranker: bool = True,
                      threshold: float | None = None, details: bool = True) -> dict:
    """Each experience ("title" or "title | description") -> ranked ESCO occupations."""
    from src.cv_pipeline.match import ABSTAIN_BELOW
    experiences = []
    for line in lines:
        line = (line or "").strip().lstrip("-*• ").strip()
        if line:
            title, _, text = line.partition("|")
            experiences.append({"title": title.strip(), "text": text.strip()})
    if not experiences:
        return {"results": []}
    matcher = runtime.matcher()
    matcher.abstain_below = float(ABSTAIN_BELOW if threshold is None else threshold)
    results = matcher.match(experiences, top_n=int(top_n), use_reranker=use_reranker)
    out = []
    for result in results:
        top = result.matches[0]
        if result.abstain:
            verdict = "incertain"
        elif result.margin < 0.15 and len(result.matches) > 1:
            verdict = "ambigu"
        else:
            verdict = "confiant"
        item = {
            "experience": result.experience or result.title,
            "verdict": verdict,
            "confidence": result.confidence, "margin": result.margin,
            "isco_consensus": result.isco_consensus,
            "matches": [{"uri": m.uri, "title": m.display_title, "title_en": m.title,
                         "isco": m.isco_group, "cosine": m.cosine,
                         "reranker": m.reranker_score, "confidence": m.confidence}
                        for m in result.matches],
            "description": top.display_description,
        }
        if details:
            item["related"] = [{"uri": n["uri"], "title": occupation_fr(n["uri"], n["title"]),
                                "jaccard": n["jaccard"]}
                               for n in matcher.related_occupations(top.uri, limit=5)]
            item["skills"] = [s.get("label_fr") or s["label"]
                              for s in matcher.skills(top.uri, limit=12)]
        out.append(item)
    return {"results": out}


class NoJobGiven(ValueError):
    """The target names no job: « stage PFE », « alternance »…"""


def resolve_options(target_job: str, limit: int = 5) -> dict:
    """What a typed target resolves to, with the alternatives, for the student to confirm.

    The interface shows the retained occupation before anything runs on it:
    a wrong one (« kinésithérapeute » -> kinesiologist) is then one click away
    from the right one, instead of silently steering a ten-minute crawl.
    """
    from src.cv_pipeline.match import clean_title
    cleaned = clean_title(target_job or "")
    if not cleaned:
        return {"cleaned": "", "empty": True, "options": []}
    result = runtime.matcher().match([cleaned], top_n=limit)[0]
    return {"cleaned": cleaned, "empty": False,
            "options": [{"uri": m.uri, "title": m.display_title, "title_en": m.title,
                         "confidence": m.confidence} for m in result.matches]}


def resolve_job(target_job: str, target_uri: str | None = None):
    """The ESCO occupation to work on: the one the student picked, else the best match.

    Raises NoJobGiven when the text names no job, rather than letting the model
    guess -- « stage PFE » resolved to `stage technician` and sent the company
    search to theatres.
    """
    from src.cv_pipeline.match import Match, clean_title
    matcher = runtime.matcher()
    if target_uri and target_uri in matcher.occupations:
        info = matcher.occupations[target_uri]
        return Match(uri=target_uri, title=info["title"], description=info["desc"],
                     isco_group=info["isco"], cosine=0.0, reranker_score=0.0, score=0.0,
                     confidence=1.0, title_fr=info.get("title_fr", ""),
                     description_fr=info.get("desc_fr", ""))
    cleaned = clean_title(target_job or "")
    if not cleaned:
        raise NoJobGiven(f"« {target_job} » ne dit pas quel métier : indique-le, par exemple "
                         "« data scientist » ou « stage développeur web ».")
    return matcher.match([cleaned], top_n=1)[0].matches[0]


# ------------------------------------------------------------------ skills
def skills_report(report, cv_text: str, target_job: str = "", target_uri: str | None = None) -> dict:
    extractor = runtime.extractor()
    report({"step": "Lecture des compétences du CV"})
    found = extractor.extract(cv_text)

    def skill(s):
        return {"uri": s.uri, "label": s.label_fr or s.label, "label_en": s.label,
                "evidence": s.evidence, "method": s.method, "score": round(s.score, 3)}

    out = {
        "skills": {
            "exact": [skill(s) for s in found.skills if s.method == "exact"],
            "semantic": [skill(s) for s in found.skills if s.method == "semantic"],
            "activity": [skill(s) for s in found.skills if s.method == "activity"],
        },
        "technologies": [{"name": t.name, "category": t.category, "hot": t.hot,
                          "linked": bool(t.esco_uri)} for t in found.technologies[:30]],
        "unmatched": found.unmatched[:30],
        "gap": None,
    }
    partial = dict(out)
    report({"step": "Compétences lues"}, partial)
    target = (target_job or "").strip()
    if not target and not target_uri:
        return out
    top = resolve_job(target, target_uri)
    report({"step": f"Comparaison avec « {top.display_title} » (et ce que ton expérience démontre)"})
    with GPU:
        gap = extractor.gap_against(runtime.graph(), top.uri, found, hops=1)

    def row(item, key="because"):
        return {"label": item.get("label_fr") or item["label"], "label_en": item["label"],
                "because": item.get(key, [])[:3] if isinstance(item.get(key), list) else item.get(key),
                "via": item.get("via"), "score": item.get("score")}

    # why a requirement is met, in the student's words: the CV's own term when it names
    # the competence, the French label of the CV's skill when the graph leads to it
    written = {s.uri: s.evidence for s in found.skills}
    french = {s.label: s.label_fr or s.label for s in found.skills}

    def held(item):
        reason = [written[item["uri"]]] if item.get("via") == "direct" and written.get(item.get("uri")) \
            else [french.get(b, b) for b in item.get("because") or []]
        return row({**item, "because": reason})

    out["gap"] = {
        "occupation": {"uri": top.uri, "title": top.display_title, "title_en": top.title},
        "coverage": gap["coverage"], "required": gap["required"],
        "coverage_with_plausible": gap.get("coverage_with_plausible", gap["coverage"]),
        "coverage_with_deduced": gap.get("coverage_with_deduced", gap["coverage"]),
        "covered": [held(c) for c in gap["covered"]],
        "plausible": [row(p) for p in gap.get("plausible", [])],
        "deduced": [row(d) for d in gap.get("deduced", [])],
        "missing": [s.get("label_fr") or s["label"] for s in gap["missing"]],
        "transversal": len(gap.get("transversal", [])),
        "graph_expansion": gap["expansion_available"],
    }
    return out


# ----------------------------------------------------------------- advisor
def ask_advisor(report, cv_text: str, question: str) -> dict:
    from src.cv_pipeline.reasoner import Reasoner
    agent = runtime.agent()
    if not Reasoner(model=agent.model).available():
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    report({"step": "Le conseiller réfléchit et consulte les outils"})
    with GPU:
        run = agent.run(cv_text, question)
    return {
        "answer": run.answer or "",
        "audit": {
            "tools": [{"tool": c["tool"], "args": c.get("args") or {}} for c in run.calls],
            "resolved_job": run.resolved_job, "seconds": round(run.seconds), "steps": run.steps,
            "deduced": [{"label": skill_fr(d["label"]), "because": d["because"]}
                        for d in run.deduced],
            "companies": len(run.companies),
            "grounded": len(run.grounded), "invented": run.invented,
            "invented_contacts": run.invented_contacts,
        },
    }


# --------------------------------------------------------------- companies
def company_catalogue(target_job: str, target_uri: str | None, departement: str | None,
                      page: int = 1, per_page: int = 50, level: int = 0, query: str = "") -> dict:
    """Every company of the student's field, ranked: levels 1-3, nearest first."""
    graph = runtime.graph()
    if graph.backend != "neo4j":
        raise RuntimeError("La liste des entreprises est momentanément indisponible : réessaie dans un instant.")
    top = resolve_job(target_job, target_uri)
    started = time.time()
    try:
        encoder = runtime.extractor().encoder            # ranks a broad job's sectors by meaning
    except Exception:                                    # noqa: BLE001 - the list works without it
        encoder = None
    out = runtime.recommender().catalogue({"uri": top.uri, "title": top.display_title}, departement,
                                          page=page, per_page=per_page, encoder=encoder, level=level, query=query)
    out["occupation"] = {"uri": top.uri, "title": top.display_title}
    out["seconds"] = round(time.time() - started, 2)
    return out


def recheck_company(report) -> dict:
    """Check again the companies students reported (the one just reported first)."""
    from src.cv_pipeline.companies import recheck
    from src.cv_pipeline.company_base import default_base
    report({"step": "Nouvelle visite du site de l'entreprise"})
    base = default_base()
    return recheck(runtime.graph(), base if base.available() else None, limit=3, days=100000)


def add_company(report, website: str, name: str, country: str, target_job: str,
                target_uri: str | None = None) -> dict:
    """Check a company the student knows and store it in the graph."""
    from src.cv_pipeline.companies import add_company as check
    graph = runtime.graph()
    if graph.backend != "neo4j":
        raise RuntimeError("La liste des entreprises est momentanément indisponible : réessaie dans un instant.")
    fallback = ""
    if (country or "FR").upper() != "FR":
        # abroad there is no register to give the activity: the student's field does
        if not (target_job or "").strip():
            raise ValueError("Indique ton métier visé : il dit dans quel secteur ranger l'entreprise.")
        codes = graph.naf_codes_for([resolve_job(target_job, target_uri).uri])
        fallback = codes[0] if codes else ""
    report({"step": "Vérification du site de l'entreprise"})
    lead, why = check(website, name, country, fallback)
    if lead is None:
        raise ValueError(why)
    graph.upsert_companies([lead])
    return {"company": lead.as_dict() | {"display_name": _display(lead.name)}, "added": True}


def _display(name: str) -> str:
    from src.cv_pipeline.companies import display_name
    return display_name(name)


def company_row(row: dict, target_job: str) -> dict:
    from src.cv_pipeline.companies import display_name, mailto, official_page
    company, path = dict(row["company"]), dict(row["path"])
    path["occupation_fr"] = occupation_fr(path.get("occupation_uri", ""), path.get("occupation", ""))
    path["skills_fr"] = [skill_fr(s) for s in (path.get("shared_skills") or [])]
    return {"company": company | {"display_name": display_name(company.get("name", "")),
                                  "official_page": official_page(company["siren"])},
            "path": path, "standard_mailto": mailto(company, target_job or "stage")}


def search_companies(report, target_job: str, departement: str | None, cv_text: str = "",
                     target_uri: str | None = None, user: dict | None = None) -> dict:
    global _prefetch
    graph = runtime.graph()
    if graph.backend != "neo4j":
        raise RuntimeError("La liste des entreprises est momentanément indisponible : réessaie dans un instant.")
    extractor, recommender = runtime.extractor(), runtime.recommender()
    departement = (departement or "").strip().upper() or None
    report({"step": "Lecture du profil"})
    top = resolve_job(target_job, target_uri)
    found = extractor.extract(cv_text) if (cv_text or "").strip() else None
    skill_uris = found.uris if found else []
    evidence = []
    if found:
        with GPU:
            gap = extractor.gap_against(graph, top.uri, found)
        evidence = ([c["label"] for c in gap["covered"]] + [p["label"] for p in gap["plausible"]]
                    + [d["label"] for d in gap.get("deduced", [])])
    target = {"uri": top.uri, "title": top.title, "evidence": evidence}
    if _prefetch is not None and _prefetch.is_alive():
        report({"step": "Fin de la préparation du lot précédent"})
        _prefetch.join()
    from backend import accounts
    shown = accounts.get_shown(user) if user else None      # per account; None = the shared list
    ready = recommender.in_graph(skill_uris, target, departement=departement, shown=shown)
    occupation = {"uri": top.uri, "title": top.display_title}
    report({"step": "Recherche sur les sites des entreprises du secteur", "found": 0, "tried": 0},
           {"occupation": occupation,
            "ready": [company_row(r, target_job) for r in ready]})
    started = time.time()
    batch = recommender.next_batch(
        skill_uris, target, departement=departement, shown=shown,
        progress=lambda f, t: report({"found": f, "tried": t,
                                      "seconds": round(time.time() - started)}))
    rows = batch["companies"]
    if user:
        accounts.save_shown(user, shown)

    def prefetch():
        try:
            recommender.prefetch(skill_uris, target, departement=departement, shown=shown)
        except Exception:                                # noqa: BLE001 - best effort
            logging.exception("prefetch failed")
    _prefetch = threading.Thread(target=prefetch, daemon=True, name="prefetch")
    _prefetch.start()
    return {"occupation": occupation,
            "companies": [company_row(r, target_job) for r in rows],
            "collected": batch["collected"], "exhausted": bool(batch.get("exhausted")),
            "sectors": sorted({f'{r["path"]["sector"]} {r["path"].get("sector_label") or ""}'.strip()
                               for r in rows})}


def reset_companies(user: dict | None = None) -> dict:
    """Forget which companies this student was shown (not which sites were examined)."""
    if user:
        from backend import accounts
        accounts.reset_shown(user)
    else:
        runtime.recommender().ledger.reset()
    return {"ok": True}


# ------------------------------------------------------------------ letters
def write_letter(report, company: dict, path: dict, target_job: str, cv_text: str, name: str = "") -> dict:
    from src.cv_pipeline.letter import MAILTO_SAFE_LENGTH, mailto_with, write_letter as write
    reasoner = runtime.reasoner()
    if reasoner is None:
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    report({"step": f"Lecture du site {company.get('website', '')} et rédaction"})
    skills = [skill_fr(s) for s in (path.get("shared_skills") or [])][:6]
    with GPU:
        letter = write(reasoner, company, path, target_job, cv_text,
                       fetcher=runtime.recommender().finder.fetcher, skills=skills)
    if name.strip():                       # signed by the code, never by the model
        letter.text = f"{letter.text.rstrip()}\n{name.strip()}\n"
    link = mailto_with(company.get("email", ""), target_job, letter.text)
    return letter.as_dict() | {"mailto": link, "mailto_too_long": len(link) > MAILTO_SAFE_LENGTH}


def prepare_interview(report, item: dict, cv_text: str) -> dict:
    """Likely questions, answers drawn from the CV, the company in a few facts (interview.py)."""
    from src.cv_pipeline.interview import prepare
    reasoner = runtime.reasoner()
    if reasoner is None:
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    report({"step": f"Lecture du site {item.get('website') or ''} et préparation des questions"})
    company = {"name": item.get("name", ""), "city": item.get("city", ""), "website": item.get("website", "")}
    out = prepare(reasoner, company, item.get("target_job", ""), cv_text,
                  fetcher=runtime.recommender().finder.fetcher)
    return out.as_dict() | {"company_name": item.get("name", ""), "target_job": item.get("target_job", "")}


# -------------------------------------------------------------- applications
def application_view(item: dict, tracker=None) -> dict:
    from datetime import date
    from src.cv_pipeline.companies import display_name, official_page
    from src.cv_pipeline.tracker import follow_up_mailto
    tracker = tracker or runtime.tracker()
    follow = tracker.follow_up_on(item)
    return item | {"display_name": display_name(item["name"]),
                   "official_page": official_page(item["siren"]) if re.fullmatch(r"\d{9}", item["siren"] or "") else "",
                   "follow_up_on": follow.isoformat() if follow else None,
                   "due": bool(follow and follow <= date.today()),
                   "follow_up_mailto": follow_up_mailto(item) if follow else None}


def applications(tracker=None) -> dict:
    tracker = tracker or runtime.tracker()
    return {"items": [application_view(i, tracker) for i in tracker.all()],
            "summary": tracker.summary()}


# ------------------------------------------------------------------- offers
def search_offers(report, target_job: str, departement: str | None = None,
                  target_uri: str | None = None) -> dict:
    """Internship and work-study offers in the student's field (see offers.py)."""
    from src.cv_pipeline.offers import Target, classify, company_feeds, dedupe, judge_relevance
    matcher, graph = runtime.matcher(), runtime.graph()
    departement = (departement or "").strip().upper() or None
    top = resolve_job(target_job, target_uri)
    neighbours = {n["uri"] for n in matcher.related_occupations(top.uri, limit=10)}
    target = Target(top.uri, top.display_title, top.isco_group, neighbours)
    found, stats = [], {"sources": {}}

    if graph.backend == "neo4j":
        report({"step": "Lecture des offres publiées par les entreprises du secteur"})
        query = [{"uri": top.uri, "weight": 1.0, "shared_skills": []}]
        rows = graph.recommend_companies(query, limit=60, departement=departement)
        companies = [r["company"] for r in rows]
        feed_offers, feed_stats = company_feeds(
            companies, runtime.recommender().finder.fetcher,
            progress=lambda done, n: report({"step": f"Sites des entreprises : {done}/{len(companies)}",
                                             "found": n}))
        stats["feeds"] = feed_stats
        found += feed_offers
    for offer in found:
        stats["sources"][offer.source] = stats["sources"].get(offer.source, 0) + 1

    found = dedupe([classify(o) for o in found])
    internships = [o for o in found if o.kind]
    report({"step": f"Tri de {len(internships)} offres de stage ou d'alternance par métier"})
    judged = judge_relevance(internships, target, matcher) if internships else []
    kept = [o for o in judged if o.relevance]
    if departement:
        kept = [o for o in kept if not o.departement or o.departement == departement]
    order = {"même métier": 0, "métier voisin": 1, "même famille": 2}
    kept.sort(key=lambda o: (order[o.relevance], o.published and -int(o.published.replace("-", "") or 0)))
    stats.update({"read": len(found), "not_internship": len(found) - len(internships),
                  "off_field": len(internships) - len([o for o in judged if o.relevance]),
                  "kept": len(kept)})
    return {"occupation": {"uri": top.uri, "title": top.display_title},
            "offers": [o.as_dict() for o in kept], "stats": stats}


# --------------------------------------------------------------------- CVs
IMPORT_STEPS = {"text": "Je range ton CV dans les sections",
                "github": "Lecture de tes dépôts GitHub publics, puis une ligne par projet"}


def import_resume(report, kind: str, payload, base: dict | None = None) -> dict:
    """A CV filled from an existing CV (text) or GitHub. Every line
    the model writes is checked against its source; what fails is returned in
    `dropped`, so the student sees what was left out."""
    from src.cv_pipeline import resume_import
    from src.cv_pipeline.reasoner import Reasoner
    reasoner = Reasoner()
    if kind == "text" and not reasoner.available():
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    report({"step": IMPORT_STEPS[kind]})
    try:
        encoder = runtime.extractor().encoder          # checks a French line against an English source
    except Exception:                                    # noqa: BLE001 - the word check still runs
        encoder = None
    if kind == "text":
        data, dropped = resume_import.from_text(payload, reasoner, encoder)
    else:
        data, dropped = resume_import.from_github(payload, reasoner if reasoner.available() else None,
                                                  encoder=encoder)
    report({"step": "Vérification : chaque ligne doit venir de la source"})
    data = resume_import.tidy_skills(resume_import.merge(base, data) if base else data)
    return {"data": data, "dropped": dropped, "source": kind}


def _pdf_text(data: bytes) -> str:
    """Text of an uploaded PDF; the file is deleted at once."""
    from src.cv_pipeline.cv_parser import pdf_text
    handle, name = tempfile.mkstemp(suffix=".pdf")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        # page footers of generated PDFs ("Page 1 of 3", "Page 1 sur 3")
        return re.sub(r"(?im)^\s*page\s+\d+\s+(?:of|sur|de)\s+\d+\s*$", "", pdf_text(name))
    except Exception:                                    # noqa: BLE001 - reported as unreadable
        return ""
    finally:
        Path(name).unlink(missing_ok=True)


def import_mix(report, pdfs: list, text: str = "", github: str = "", base: dict | None = None) -> dict:
    """One CV from everything the student has: CVs in PDF (their own, the one
    Indeed or Europass lets them download), pasted text, their GitHub. Sources are
    read in parallel, then merged in a fixed order -- what the student wrote
    themselves first, GitHub last -- so a duplicate keeps the most curated
    version. Each dropped line says its source."""
    from concurrent.futures import ThreadPoolExecutor

    from src.cv_pipeline import resume_import
    from src.cv_pipeline.reasoner import Reasoner
    reasoner = Reasoner()
    online = reasoner.available()
    try:
        encoder = runtime.extractor().encoder
    except Exception:                                    # noqa: BLE001 - the word check still runs
        encoder = None

    tasks = []                                           # (label, function) in merge order
    for name, data in pdfs:
        tasks.append((name, lambda data=data, name=name: _from_cv_text(_pdf_text(data), name, reasoner, encoder, online)))
    if (text or "").strip():
        tasks.append(("Texte ajouté", lambda: _from_cv_text(text, "Texte ajouté", reasoner, encoder, online)))
    if (github or "").strip():
        tasks.append((f"GitHub {github.strip()}", lambda: resume_import.from_github(
            github, reasoner if online else None, encoder=encoder)))
    if not tasks:
        raise ValueError("Ajoute au moins une source.")

    report({"step": f"Lecture de {len(tasks)} source(s) en parallèle : " + ", ".join(label for label, _ in tasks)})
    results, problems = [], []
    with ThreadPoolExecutor(max_workers=min(4, len(tasks))) as pool:
        futures = [(label, pool.submit(work)) for label, work in tasks]
        for label, future in futures:
            try:
                results.append((label, *future.result()))
            except Exception as problem:                 # noqa: BLE001 - one source failing keeps the others
                problems.append({"source": label, "error": str(problem)})
            report({"step": f"{len(results) + len(problems)}/{len(tasks)} source(s) lue(s)"})
    if not results:
        raise ValueError(" ; ".join(f"{p['source']} : {p['error']}" for p in problems))

    report({"step": "Fusion des sources et vérification"})
    data, dropped = base, []
    for label, cv, lost in results:
        data = resume_import.merge(data, cv, encoder)
        dropped += [{**d, "source": label} for d in lost]
    data = resume_import.tidy_skills(data)
    return {"data": data, "dropped": dropped, "source": "mix", "problems": problems,
            "sources": [label for label, *_ in results]}


def _from_cv_text(text: str, label: str, reasoner, encoder, online: bool):
    from src.cv_pipeline import resume_import
    if not (text or "").strip():
        raise ValueError("aucun texte lisible (PDF scanné ?)")
    if not online:
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    return resume_import.from_text(text, reasoner, encoder)


_GRAPH_CONTEXT: dict = {}


def resume_graph_context(report, cv: dict, target_job: str) -> dict | None:
    """The target job's essential skills against this CV, from the graph: covered,
    deduced (with Nemotron), missing. Cached per (CV text, job): a conversation
    asks it once, not at every message."""
    import hashlib

    from src.cv_pipeline.resume_agent import cv_text
    target = (target_job or "").strip()
    if not target:
        return None
    text = cv_text(cv)
    key = hashlib.sha256(f"{target}\n{text}".encode()).hexdigest()
    if key not in _GRAPH_CONTEXT:
        report({"step": f"Graphe : compétences essentielles de « {target} » comparées à ton CV"})
        gap = skills_report(lambda *a, **k: None, text, target).get("gap")
        if not gap:
            return None
        if len(_GRAPH_CONTEXT) > 50:
            _GRAPH_CONTEXT.clear()
        _GRAPH_CONTEXT[key] = {
            "occupation": gap["occupation"]["title"],
            "covered": [c["label"] for c in gap["covered"]] + [p["label"] for p in gap["plausible"]],
            "deduced": [d["label"] for d in gap["deduced"]],
            "missing": gap["missing"],
            "coverage": gap.get("coverage_with_deduced", gap["coverage"]),
            "target": target,
        }
    return _GRAPH_CONTEXT[key]


def site_help(report, question: str, history: list, state: dict) -> dict:
    """The site assistant: how to use the platform, with links to the right pages."""
    from src.cv_pipeline.reasoner import Reasoner
    from src.cv_pipeline.site_help import answer
    reasoner = Reasoner()
    if not reasoner.available():
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    report({"step": "L'assistant cherche la bonne page"})
    return answer(question, history, state, reasoner)


_REPOS: dict = {}            # GitHub user -> (time, repositories with README), for an hour
REPO_TTL, REPO_READMES = 3600, 8


def github_repos(username: str, fetch=None) -> list:
    """The student's public repositories and the README of the most recent ones,
    read through GitHub's public API (60 requests an hour without a key: cached)."""
    import urllib.parse
    from src.cv_pipeline import resume_import
    fetch = fetch or resume_import._get
    key = username.lower()
    if key in _REPOS and time.time() - _REPOS[key][0] < REPO_TTL:
        return _REPOS[key][1]
    repos = [r for r in fetch(f"{resume_import.GITHUB_API}/users/{urllib.parse.quote(username)}/repos"
                              "?per_page=100&sort=pushed") if not r.get("fork") and not r.get("archived")]
    for repo in repos[:REPO_READMES]:
        try:
            repo["readme"] = resume_import._readme_text(fetch(
                f"{resume_import.GITHUB_API}/repos/{urllib.parse.quote(username)}/"
                f"{urllib.parse.quote(repo['name'])}/readme", raw=True))
        except Exception:                                # noqa: BLE001 - a README is optional
            repo["readme"] = ""
    _REPOS[key] = (time.time(), repos)
    return repos


def github_user(*cvs: dict) -> str:
    """The GitHub account named in the CVs' links, if any."""
    for cv in cvs:
        for link in (cv.get("header") or {}).get("links") or []:
            found = re.search(r"github\.com/([A-Za-z0-9-]{1,39})(?:[/?#]|$)", link.get("url") or "")
            if found:
                return found.group(1)
    return ""


def resume_review(report, cv: dict, target_job: str = "") -> dict:
    """The CV read line by line against the target job's skills (resume_review.py)."""
    from src.cv_pipeline.reasoner import Reasoner
    from src.cv_pipeline.resume_review import review
    reasoner = Reasoner()
    if not reasoner.available():
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    graph = None
    try:
        graph = resume_graph_context(report, cv, target_job)
    except Exception:                                    # noqa: BLE001 - the review works without it
        logging.exception("graph context for the CV review failed")
    try:
        encoder = runtime.extractor().encoder
    except Exception:                                    # noqa: BLE001
        encoder = None
    report({"step": "Je relis chaque ligne de ton CV"})
    out = review(cv, reasoner, target_job, graph, encoder, report)
    out["coverage"] = (graph or {}).get("coverage")
    out["occupation"] = (graph or {}).get("occupation")
    return out


def resume_chat(report, cv: dict, history: list, target_job: str = "", graph: dict | None = None,
                others: list | None = None, files: list | None = None) -> dict:
    """One turn of the CV chat: the graph context for the target job, then
    Nemotron's proposal, applied and checked by code (nothing saved yet)."""
    from src.cv_pipeline.reasoner import Reasoner
    from src.cv_pipeline.resume_agent import propose
    reasoner = Reasoner()
    if not reasoner.available():
        raise RuntimeError("Le copilote est momentanément indisponible : réessaie dans un instant.")
    # the page sends back the graph context of the conversation's first turn: the
    # target's skills do not change while the student edits the CV
    if not (graph and graph.get("target") == (target_job or "").strip()):
        graph = None
        try:
            graph = resume_graph_context(report, cv, target_job)
        except Exception:                                # noqa: BLE001 - the chat works without it
            logging.exception("graph context for the CV chat failed")
    try:
        encoder = runtime.extractor().encoder
    except Exception:                                    # noqa: BLE001 - the word check still runs
        encoder = None
    # the reserve: what the student did outside this CV (other CVs, GitHub)
    from src.cv_pipeline.resume_agent import reserve
    report({"step": "Recherche de ce que tu as fait ailleurs (autres CV, GitHub)"})
    repos, username = [], github_user(cv, *(data for _, data in others or []))
    if username:
        try:
            repos = github_repos(username)
        except Exception:                                # noqa: BLE001 - the chat works without it
            logging.exception("GitHub repositories for the CV chat failed")
    try:
        pool = reserve(cv, others, repos, encoder)
    except Exception:                                    # noqa: BLE001
        logging.exception("CV chat reserve failed")
        pool = []
    report({"step": "Je prépare mes propositions"})
    out = propose(cv, history, reasoner, graph, target_job, encoder, pool, files)
    out["reserve"] = [{"id": r["id"], "origin": r["origin"],
                       "title": r["item"].get("title") or r["item"].get("role")} for r in pool]
    from src.cv_pipeline.resume import check
    out["graph"] = graph
    out["issues"] = check(out["data"])                   # the format rules, on the proposal
    return out
