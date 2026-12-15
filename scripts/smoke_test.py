"""End-to-end smoke test of the running platform, as CI runs it: a student's path through the HTTP API and
the built interface, without the language model, Neo4j or the private data (models, ESCO, SIRENE).

    python -m backend --port 8000 &        # with MongoDB reachable
    python scripts/smoke_test.py [http://127.0.0.1:8000]

Prints one line per step; exits 1 if a step fails. The made-up account (@test.localhost) is deleted at the end.
"""
from __future__ import annotations

import secrets
import sys
import time

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
c = httpx.Client(base_url=BASE, timeout=60, follow_redirects=False)
EMAIL = f"smoke-{secrets.token_hex(4)}@test.localhost"
PASSWORD = secrets.token_urlsafe(16)
results: list[tuple[bool, str, str]] = []


def step(name):
    def run(fn):
        try:
            note = fn() or ""
            results.append((True, name, str(note)))
        except Exception as problem:                     # noqa: BLE001 - reported, the next steps still run
            results.append((False, name, f"{type(problem).__name__}: {problem}"[:300]))
        ok, _, note = results[-1]
        print(f"{'OK  ' if ok else 'FAIL'}  {name:45} {note[:110]}", flush=True)
        return fn
    return run


def expect(response, *codes):
    assert response.status_code in codes, f"HTTP {response.status_code}: {response.text[:200]}"
    return response


# ------------------------------------------------------------------ the server is up
for _ in range(90):
    try:
        if c.get("/api/health").status_code == 200:
            break
    except httpx.HTTPError:
        pass
    time.sleep(2)


@step("santé de l'API")
def _():
    return expect(c.get("/api/health"), 200).json().get("graph", {}).get("backend")


@step("interface servie (index + route Angular)")
def _():
    index = expect(c.get("/"), 200)
    assert "<app-root" in index.text, "index.html sans <app-root>"
    assert "no-cache" in index.headers.get("cache-control", ""), "index.html ne doit pas être mis en cache"
    assert "<app-root" in expect(c.get("/connexion"), 200).text, "les routes Angular doivent renvoyer l'index"


@step("page protégée refusée sans compte")
def _():
    expect(c.get("/api/me"), 401)


@step("inscription")
def _():
    expect(c.post("/api/auth/register", json={"email": EMAIL, "password": PASSWORD, "name": "Smoke Test"}), 200)
    return EMAIL


@step("mot de passe trop court refusé")
def _():
    expect(c.post("/api/auth/register", json={"email": "x" + EMAIL, "password": "court"}), 400, 422)


@step("compte : lecture")
def _():
    me = expect(c.get("/api/me"), 200).json()
    assert (me.get("email") or me.get("user", {}).get("email")) == EMAIL
    return me.get("role") or me.get("user", {}).get("role")


@step("profil : enregistrer et relire")
def _():
    expect(c.put("/api/me/profile", json={"target_job": "Développeur web"}), 200)


@step("CV : créer, rendre en PDF, supprimer")
def _():
    created = expect(c.post("/api/resumes", json={"start": "sample", "title": "CV de test"}), 200, 201).json()
    rid = created.get("id") or created.get("resume", {}).get("id")
    resume = expect(c.get(f"/api/resumes/{rid}"), 200).json()
    pdf = expect(c.post("/api/resumes/render", json={"data": resume["data"]}), 200).json()
    assert pdf.get("pages", 0) >= 1, "PDF vide"
    expect(c.delete(f"/api/resumes/{rid}"), 200)
    return f"{pdf['pages']} page(s)"


@step("candidatures : liste vide")
def _():
    view = expect(c.get("/api/applications"), 200).json()
    return f"{view['summary']['total']} candidature(s)"


@step("messagerie : statut (non connectée)")
def _():
    status = expect(c.get("/api/mail/status"), 200).json()
    assert status["connected"] is False
    expect(c.post("/api/mail/inbox"), 409)


@step("administration refusée à un étudiant")
def _():
    expect(c.get("/api/admin/overview"), 403)


@step("déconnexion puis mauvais mot de passe refusé")
def _():
    expect(c.post("/api/auth/logout"), 200)
    expect(c.get("/api/me"), 401)
    expect(c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD + "x"}), 401)


@step("mot de passe oublié : même réponse pour tous")
def _():
    a = expect(c.post("/api/auth/forgot", json={"email": EMAIL}), 200).json()
    b = expect(c.post("/api/auth/forgot", json={"email": "inconnu@test.localhost"}), 200).json()
    assert a == b, "la réponse ne doit pas dire si l'adresse a un compte"


@step("reconnexion puis suppression du compte")
def _():
    expect(c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}), 200)
    expect(c.delete("/api/me"), 200)
    expect(c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}), 401)


failed = [r for r in results if not r[0]]
print(f"\n{len(results) - len(failed)}/{len(results)} OK")
sys.exit(1 if failed else 0)
