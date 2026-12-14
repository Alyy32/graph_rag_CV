"""Every route of the site, in the order a student uses them, with a made-up student (account deleted at the end).

Run with the API started:  python scripts/check_site.py   -- about 6 minutes, prints one line per step."""
import base64, io, json, secrets, sys, time, traceback
import httpx
from PIL import Image

CV = """Sam Exemple
Étudiant ingénieur en informatique — Polytech Dijon
sam.exemple@test.localhost
Stagiaire développeur — Entreprise Exemple, Dijon — juin à août 2026
Développement d'une API REST en Python (FastAPI) pour la gestion des stocks.
Mise en place de tests automatisés avec pytest et intégration continue avec GitLab CI.
Projet — Application web de covoiturage étudiant en Angular et PostgreSQL, 2025.
Compétences : Python, FastAPI, Angular, PostgreSQL, Git, Docker, Linux.
Langues : anglais C1."""
JOB = "développeur de logiciels"
c = httpx.Client(base_url="http://localhost:8000", timeout=300)
results, ctx = [], {}


def step(name):
    def wrap(fn):
        t = time.time()
        try:
            note = fn() or ""
            results.append(("OK", name, time.time() - t, str(note)[:150]))
        except Exception as e:                                    # noqa: BLE001
            results.append(("FAIL", name, time.time() - t, f"{type(e).__name__}: {e}"[:300]))
        r = results[-1]
        print(f"{r[0]:4} {r[2]:6.1f}s  {r[1]:42} {r[3]}", flush=True)
        return fn
    return wrap


def ok(r, code=200):
    assert r.status_code == code, f"HTTP {r.status_code}: {r.text[:200]}"
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


def job(r, limit=420):
    j = ok(r)
    t = time.time()
    while j.get("status") == "running":
        assert time.time() - t < limit, "job too long"
        time.sleep(2)
        j = ok(c.get(f"/api/jobs/{j['id']}"))
    assert j["status"] == "done", f"job {j['status']}: {j.get('error')}"
    return j["result"]


for _ in range(60):
    try:
        if not c.get("/api/health").json().get("loading", True):
            break
    except Exception:
        pass
    time.sleep(3)
pw = "E2e-" + secrets.token_urlsafe(12) + "7!"
EMAIL = "e2e-check@test.localhost"
try:
    @step("santé + chiffres")
    def _():
        h = ok(c.get("/api/health")); m = ok(c.get("/api/metrics"))
        return f"graph={h.get('graph')} metrics_keys={len(m)}"

    @step("inscription")
    def _():
        r = c.post("/api/auth/register", json={"email": EMAIL, "password": pw, "name": "Sam Exemple"})
        assert r.status_code in (200, 201), r.text[:200]
        return ok(c.get("/api/me"))["email"]

    @step("profil : lire + enregistrer")
    def _():
        ok(c.get("/api/me/profile"))
        p = ok(c.put("/api/me/profile", json={"target_job": JOB, "departement": "21", "file_name": "cv.pdf"}))
        assert p.get("departement") == "21", p
        return f"métier={p.get('target_job')}"

    @step("métier visé : résoudre le titre")
    def _():
        r = ok(c.post("/api/occupations/resolve", json={"text": JOB}))
        opts = r.get("options") or r.get("candidates") or []
        ctx["uri"] = (opts[0].get("uri") if opts else None) or r.get("uri")
        return f"{len(opts)} choix, 1er={opts[0].get('title') if opts else r}"

    @step("métiers proches des expériences")
    def _():
        r = ok(c.post("/api/occupations/match", json={"experiences": CV.splitlines()[3:7], "top_n": 3, "use_reranker": True}))
        first = r["results"][0]
        return f"{len(r['results'])} lignes, ex: {json.dumps(first, ensure_ascii=False)[:90]}"

    @step("CV : objectif (lecture du CV)")
    def _():
        r = ok(c.post("/api/cv/objective", json={"cv_text": CV}))
        return f"objectif={(r.get('objective') or {}).get('title') or r.get('titles')}"

    @step("CV : créer exemple / vide / à l'oral")
    def _():
        s = ok(c.post("/api/resumes", json={"start": "sample", "title": "Exemple"}))
        b = ok(c.post("/api/resumes", json={"start": "blank", "title": "Vide"}))
        t = ok(c.post("/api/resumes", json={"start": "talk", "title": "Oral"}))
        ctx.update(sample=s, blank=b, talk=t)
        lst = ok(c.get("/api/resumes"))
        n = len(lst.get("resumes", lst) if isinstance(lst, dict) else lst)
        return f"{n} CV, oral prérempli: {t['data'].get('name') or t['data'].get('identity')}"

    @step("CV : ouvrir + enregistrer")
    def _():
        r = ok(c.get(f"/api/resumes/{ctx['sample']['id']}"))
        r2 = ok(c.put(f"/api/resumes/{r['id']}", json={"title": "Exemple modifié", "target_job": JOB, "data": r["data"]}))
        assert r2["title"] == "Exemple modifié"
        return "titre changé"

    @step("CV : rendu PDF (Typst)")
    def _():
        r = ok(c.post("/api/resumes/render", json={"data": ctx["sample"]["data"]}))
        ctx["pdf"] = base64.b64decode(r["pdf"].split(",")[-1])
        assert ctx["pdf"][:4] == b"%PDF"
        return f"{r['pages']} page(s), {len(ctx['pdf'])//1024} Ko, {len(r['issues'])} remarque(s)"

    @step("CV : lire un PDF déposé")
    def _():
        r = ok(c.post("/api/cv/pdf", files={"file": ("cv.pdf", ctx["pdf"], "application/pdf")}))
        return f"{len(r.get('text', ''))} caractères lus"

    @step("CV : photo")
    def _():
        buf = io.BytesIO(); Image.new("RGB", (300, 400), (210, 150, 90)).save(buf, "JPEG")
        r = ok(c.post("/api/resumes/photo", files={"file": ("photo.jpg", buf.getvalue(), "image/jpeg")}))
        return f"photo {len(r['photo'])} car."

    @step("CV : importer du texte (IA)")
    def _():
        r = job(c.post("/api/resumes/import/text", json={"text": CV, "base": None}))
        ctx["imported"] = r["data"]
        return f"{len(r['data'].get('experience', []))} exp., {len(r['dropped'])} écarté(s)"

    @step("CV : importer GitHub (compte public octocat)")
    def _():
        r = job(c.post("/api/resumes/import/github", json={"username": "octocat", "base": None}))
        return f"{len(r['data'].get('projects', []))} projet(s)"

    @step("CV : mélange PDF + texte (IA)")
    def _():
        r = job(c.post("/api/resumes/import/mix", data={"github": "", "text": "Bénévole — Banque alimentaire de Dijon, 2024."},
                       files=[("pdfs", ("cv.pdf", ctx["pdf"], "application/pdf"))]))
        return f"sources={r.get('sources')} problèmes={r.get('problems')}"

    @step("CV : assistant de rédaction (IA)")
    def _():
        r = job(c.post("/api/resumes/chat", json={"data": ctx["imported"], "target_job": JOB, "graph": None,
                       "resume_id": ctx["blank"]["id"],
                       "history": [{"role": "user", "content": "Ajoute la compétence Docker et raccourcis mon titre."}]}))
        return f"appliqué={r['applied']} refusé={[x['why'][:40] for x in r['rejected']]} | {r['message'][:60]}"

    @step("CV : à l'oral, CV vide construit en parlant (IA)")
    def _():
        r = job(c.post("/api/resumes/chat", json={"data": ctx["talk"]["data"], "target_job": "aide-soignant", "graph": None,
                       "resume_id": ctx["talk"]["id"], "history": [{"role": "user", "content":
                       "J'ai fait un stage de six semaines à l'EHPAD Les Tilleuls à Beaune en 2025, j'aidais les résidents pour la toilette et les repas."}]}))
        ex = r['data'].get('experience') or []
        return f"appliqué={r['applied']} exp={[e.get('title') or e.get('role') for e in ex]} | {r['message'][:50]}"

    @step("CV : supprimer")
    def _():
        ok(c.delete(f"/api/resumes/{ctx['blank']['id']}"))
        return "supprimé"

    @step("aide du site (IA)")
    def _():
        r = job(c.post("/api/help", json={"question": "Comment je trouve des entreprises près de Dijon ?", "history": [],
                                          "page": "entreprises", "has_cv": True, "target_job": JOB}))
        return f"{r['message'][:90]} | liens={[l.get('label') or l.get('path') for l in r['links']]}"

    @step("mes atouts : écart de compétences")
    def _():
        r = job(c.post("/api/skills", json={"cv_text": CV, "target_job": JOB, "target_uri": ctx.get("uri")}))
        g = r["gap"] or {}
        return f"couverture={g.get('coverage')} requis={g.get('required')} exactes={len(r['skills']['exact'])} déduites={len(r['skills']['activity'])}"

    @step("conseiller (IA)")
    def _():
        r = job(c.post("/api/advisor", json={"cv_text": CV, "question": "Quelles compétences dois-je renforcer pour un stage en développement ?"}))
        return str(r.get("answer"))[:110]

    @step("entreprises : fraîcheur + pays")
    def _():
        f = ok(c.get("/api/companies/freshness")); p = ok(c.get("/api/companies/countries"))
        return f"{json.dumps(f, ensure_ascii=False)[:90]} | {len(p)} pays"

    @step("entreprises : catalogue dép. 21")
    def _():
        r = ok(c.post("/api/companies/catalogue", json={"target_job": JOB, "target_uri": ctx.get("uri"), "departement": "21",
                                                       "page": 1, "per_page": 50, "level": 0, "query": ""}))
        assert r["total"] >= 500, r["total"]
        assert r["bands"].get("dans ton département", 0) > 0, r["bands"]
        ctx["cat"] = r
        return f"{r['total']} entr., niveaux={r['levels']} bandes={r['bands']} centre={r.get('centre')}"

    @step("entreprises : filtre e-mail + recherche texte")
    def _():
        r = ok(c.post("/api/companies/catalogue", json={"target_job": JOB, "target_uri": ctx.get("uri"), "departement": "21",
                                                       "page": 1, "per_page": 50, "level": 1, "query": ""}))
        assert all(x["level"] == 1 for x in r["companies"])
        ctx["mail_row"] = r["companies"][0]
        name = r["companies"][0]["name"].split()[0]
        q = ok(c.post("/api/companies/catalogue", json={"target_job": JOB, "target_uri": ctx.get("uri"), "departement": "21",
                                                       "page": 1, "per_page": 50, "level": 0, "query": name}))
        assert any(name.lower() in x["name"].lower() for x in q["companies"])
        return f"{len(r['companies'])} par e-mail | « {name} » → {q.get('shown', len(q['companies']))}"

    @step("entreprises : page 2")
    def _():
        r = ok(c.post("/api/companies/catalogue", json={"target_job": JOB, "target_uri": ctx.get("uri"), "departement": "21",
                                                       "page": 2, "per_page": 50, "level": 0, "query": ""}))
        first = {x["siren"] for x in ctx["cat"]["companies"]}
        assert not first & {x["siren"] for x in r["companies"]}, "page 2 répète la page 1"
        return f"{len(r['companies'])} autres"

    @step("API publique /api/v1/companies")
    def _():
        r = ok(c.get("/api/v1/companies", params={"naf": "62.01Z", "departement": "21", "per_page": 5}))
        return json.dumps(r, ensure_ascii=False)[:120]

    @step("entreprises : recherche guidée (ancienne)")
    def _():
        r = job(c.post("/api/companies/search", json={"target_job": JOB, "target_uri": ctx.get("uri"), "departement": "21", "cv_text": CV}))
        return f"{len(r['companies'])} entr., secteurs={r.get('sectors', [])[:3]}"

    @step("offres de stage")
    def _():
        r = job(c.post("/api/offers/search", json={"target_job": JOB, "target_uri": ctx.get("uri"), "departement": "21"}))
        return json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in r.items()}, ensure_ascii=False)[:130]

    @step("entreprises : ajouter par son site")
    def _():
        r = job(c.post("/api/companies/add", json={"website": "https://www.cadoles.com", "name": "", "country": "FR",
                                                   "target_job": JOB, "target_uri": ctx.get("uri")}))
        return f"{r['company'].get('name')} ajoutée={r['added']} mail={r['company'].get('email')}"

    def as_row(r):
        return {"company": {"siren": r["siren"], "name": r["name"], "display_name": r["name"], "city": r["town"],
                            "address": r.get("address"), "headcount": r["headcount"], "website": r["website"], "email": r["email"],
                            "email_kind": r["email_kind"], "source_page": r["apply_page"], "naf": r["naf"],
                            "departement": r["departement"], "official_page": r["official_page"]},
                "path": {"occupation": r["occupation"], "occupation_fr": r["occupation"], "occupation_uri": ctx.get("uri") or "",
                         "sector": r["naf"], "sector_label": r.get("naf_label") or "", "naf": r["naf"],
                         "shared_skills": [], "skills_fr": [], "weight": 1}}

    @step("lettre de motivation (IA)")
    def _():
        row = as_row(ctx["mail_row"])
        r = job(c.post("/api/letters", json={**row, "target_job": JOB, "cv_text": CV}))
        ctx["letter"] = r
        text = r.get("text") or r.get("body") or r.get("letter") or ""
        return f"{len(str(text))} car., écarté={len(r.get('dropped', []))} — {ctx['mail_row']['name']}"

    @step("candidatures : ajouter + lister")
    def _():
        row = as_row(ctx["mail_row"])
        a = ok(c.post("/api/applications", json={"company": row["company"], "target_job": JOB,
                                                "letter": str(ctx.get("letter", {}).get("text", ""))[:4000], "personalised": True}))
        ctx["app"] = a
        v = ok(c.get("/api/applications"))
        return f"id={a['id']} statut={a.get('status')} | vue={list(v)[:5]}"

    @step("candidatures : statut + relance")
    def _():
        a = ok(c.patch(f"/api/applications/{ctx['app']['id']}", json={"status": "relancée", "note": "relance par mail"}))
        f = ok(c.post(f"/api/applications/{ctx['app']['id']}/follow-up", json={}))
        return f"statut={a.get('status')} relance={str(f.get('follow_up') or f.get('follow_ups') or f.get('status'))[:60]}"

    @step("préparer l'entretien (IA)")
    def _():
        r = job(c.post(f"/api/applications/{ctx['app']['id']}/interview", json={"cv_text": CV}))
        return f"{len(r['questions'])} questions, site lu={r['site_read']}, écarté={len(r['dropped'])}"

    @step("candidatures : retirer")
    def _():
        ok(c.delete(f"/api/applications/{ctx['app']['id']}"))
        return "retirée"

    @step("entreprises : adresse invalide (SIREN inconnu → 404)")
    def _():
        r = c.post("/api/companies/000000000/invalid", json={})
        assert r.status_code == 404, r.status_code
        return "refusé comme prévu (une vraie entreprise ne doit pas être signalée par un test)"

    @step("entreprises : remettre à zéro ma recherche")
    def _():
        return ok(c.post("/api/companies/reset", json={}))

    @step("avis (feedback)")
    def _():
        ok(c.post("/api/feedback", json={"tab": "entreprises", "useful": True, "comment": "test automatique", "context": {}}))
        return "enregistré"

    @step("admin refusé à un étudiant")
    def _():
        codes = [c.get("/api/admin/overview").status_code, c.get("/api/admin/events").status_code]
        assert all(x in (401, 403) for x in codes), codes
        return f"codes={codes}"

    @step("déconnexion + reconnexion")
    def _():
        ok(c.post("/api/auth/logout"))
        assert c.get("/api/me").status_code in (401, 403)
        assert c.post("/api/auth/login", json={"email": EMAIL, "password": "faux-mot-de-passe"}).status_code in (400, 401, 403)
        ok(c.post("/api/auth/login", json={"email": EMAIL, "password": pw}))
        return "mauvais mot de passe refusé, bon accepté"
except Exception:
    traceback.print_exc()
finally:
    r = c.request("DELETE", "/api/me", json={"password": pw})
    print("suppression du compte :", r.status_code)
    fails = [r for r in results if r[0] == "FAIL"]
    print(f"\n{len(results) - len(fails)}/{len(results)} OK")
    sys.exit(1 if fails else 0)
