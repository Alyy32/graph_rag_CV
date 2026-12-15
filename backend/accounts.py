"""Per-account data: profile, applications, activity -- and what the admin sees.

The application tracker is the same as before (src/cv_pipeline/tracker.py);
only where it is kept changes: one MongoDB document per account instead of a
local file, so each student sees their own applications.

Activity events carry a whitelist of context keys. A CV, a letter or an email
body is never logged: the dashboard counts what happened, it does not read it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.db import database
from src.cv_pipeline.tracker import Tracker

EVENT_KEYS = {"target_job", "departement", "occupation", "count", "status", "tab", "useful",
              "seconds", "company", "source", "kind"}
EVENT_TYPES = {
    "register": "Inscription", "login": "Connexion", "cv_upload": "CV importé",
    "occupations": "Métiers analysés", "skills": "Compétences analysées",
    "advisor": "Question au conseiller", "companies": "Recherche d'entreprises",
    "offers": "Recherche d'offres", "letter": "Lettre rédigée",
    "application": "Candidature suivie", "status": "Statut mis à jour",
    "follow_up": "Relance", "feedback": "Avis", "resume": "CV créé", "help": "Aide du site",
}
PROFILE_KEYS = {"target_job", "target_uri", "target_title", "departement", "objective", "file_name"}


# ------------------------------------------------------------------ activity
def log(event: str, user: dict | None, **context):
    """Record that something happened. Never raises: activity must not break a request."""
    try:
        database().events.insert_one({
            "type": event, "at": datetime.now(timezone.utc),
            "user_id": user["_id"] if user else None,
            "meta": {k: v for k, v in context.items() if k in EVENT_KEYS and v not in (None, "")}})
    except Exception:                                    # noqa: BLE001 - best effort
        pass


# ------------------------------------------------------------------- profile
def get_profile(user: dict) -> dict:
    doc = database().profiles.find_one({"_id": user["_id"]}) or {}
    out = {k: doc.get(k) for k in PROFILE_KEYS if k in doc}
    if user.get("keep_cv"):
        out["cv_text"] = doc.get("cv_text", "")
    return out


def save_profile(user: dict, changes: dict, keep_cv: bool | None = None) -> dict:
    db = database()
    if keep_cv is not None and keep_cv != bool(user.get("keep_cv")):
        db.users.update_one({"_id": user["_id"]}, {"$set": {"keep_cv": keep_cv}})
        user["keep_cv"] = keep_cv
    update = {k: v for k, v in changes.items() if k in PROFILE_KEYS}
    unset = {}
    if user.get("keep_cv") and "cv_text" in changes:
        update["cv_text"] = (changes["cv_text"] or "")[:40_000]
    elif not user.get("keep_cv"):
        unset["cv_text"] = ""                    # opting out deletes the stored CV
    operation = {"$set": update | {"updated_at": datetime.now(timezone.utc)}}
    if unset:
        operation["$unset"] = unset
    db.profiles.update_one({"_id": user["_id"]}, operation, upsert=True)
    return get_profile(user)


# --------------------------------------------------------------- applications
class AccountTracker(Tracker):
    """The tracker, kept in MongoDB under the account instead of in a file."""

    def __init__(self, user_id):
        self.user_id = user_id
        doc = database().applications.find_one({"_id": user_id}) or {}
        # stored as a list: the keys hold SIRENs or addresses, and MongoDB field
        # names must not contain dots
        self.items = {item["id"]: item for item in doc.get("items", [])}

    def save(self):
        database().applications.update_one(
            {"_id": self.user_id},
            {"$set": {"items": list(self.items.values()), "updated_at": datetime.now(timezone.utc)}},
            upsert=True)


# ------------------------------------------------------- companies already shown
def get_shown(user: dict) -> dict:
    """The companies this student was already shown: siren -> website."""
    doc = database().shown.find_one({"_id": user["_id"]}) or {}
    return {item["siren"]: item.get("website", "") for item in doc.get("items", [])}


def save_shown(user: dict, shown: dict):
    database().shown.update_one(
        {"_id": user["_id"]},
        {"$set": {"items": [{"siren": s, "website": w} for s, w in shown.items()],
                  "updated_at": datetime.now(timezone.utc)}}, upsert=True)


def reset_shown(user: dict):
    database().shown.delete_one({"_id": user["_id"]})


# ------------------------------------------------------------------- CVs
MAX_RESUMES = 20


def _resume_view(doc: dict, with_data: bool = True) -> dict:
    out = {"id": str(doc["_id"]), "title": doc.get("title", ""), "target_job": doc.get("target_job", ""),
           "updated_at": doc["updated_at"].isoformat() if doc.get("updated_at") else None,
           "created_at": doc["created_at"].isoformat() if doc.get("created_at") else None}
    if with_data:
        out["data"] = doc.get("data") or {}
    return out


def list_resumes(user: dict) -> list:
    """The student's CVs, most recently changed first (without their content)."""
    docs = database().resumes.find({"user_id": user["_id"]}, {"data": 0}).sort("updated_at", -1)
    return [_resume_view(d, with_data=False) for d in docs]


def other_resumes(user: dict, but=None, most: int = 10) -> list[tuple[str, dict]]:
    """(title, data) of the student's CVs other than `but`: the CV chat's reserve."""
    query = {"user_id": user["_id"]}
    if but is not None:
        query["_id"] = {"$ne": but}
    docs = database().resumes.find(query, {"title": 1, "data": 1}).sort("updated_at", -1).limit(most)
    return [(d.get("title", ""), d.get("data") or {}) for d in docs]


def get_resume(user: dict, resume_id) -> dict | None:
    doc = database().resumes.find_one({"_id": resume_id, "user_id": user["_id"]})
    return _resume_view(doc) if doc else None


def create_resume(user: dict, title: str, data: dict, target_job: str = "") -> dict | None:
    """A new CV, or None when the student already has the maximum."""
    db = database()
    if db.resumes.count_documents({"user_id": user["_id"]}) >= MAX_RESUMES:
        return None
    now = datetime.now(timezone.utc)
    doc = {"user_id": user["_id"], "title": title, "target_job": target_job, "data": data,
           "created_at": now, "updated_at": now}
    doc["_id"] = db.resumes.insert_one(doc).inserted_id
    return _resume_view(doc)


def save_resume(user: dict, resume_id, changes: dict) -> dict | None:
    update = {k: v for k, v in changes.items() if k in ("title", "target_job", "data") and v is not None}
    update["updated_at"] = datetime.now(timezone.utc)
    result = database().resumes.update_one({"_id": resume_id, "user_id": user["_id"]}, {"$set": update})
    return get_resume(user, resume_id) if result.matched_count else None


def delete_resume(user: dict, resume_id) -> bool:
    return database().resumes.delete_one({"_id": resume_id, "user_id": user["_id"]}).deleted_count == 1


# ---------------------------------------------------------------- the account itself
def rename(user: dict, name: str) -> dict:
    name = (name or "").strip()[:80]
    database().users.update_one({"_id": user["_id"]}, {"$set": {"name": name}})
    return {**user, "name": name}


def change_password(user: dict, current: str, new: str, session_token: str | None) -> None:
    """A new password. An account made with Google has none yet: it can set one without the old one.
    Every other session is closed (a stolen session ends with the old password)."""
    from backend import auth
    if user.get("password") and not auth.verify_password(current or "", user["password"]):
        raise auth.AuthError("Mot de passe actuel incorrect.", 401)
    if len(new or "") < auth.MIN_PASSWORD:
        raise auth.AuthError(f"Le mot de passe doit faire au moins {auth.MIN_PASSWORD} caractères.")
    if new.lower() == user["email"] or new.lower() in ("motdepasse", "password", "12345678"):
        raise auth.AuthError("Ce mot de passe est trop facile à deviner.")
    db = database()
    db.users.update_one({"_id": user["_id"]}, {"$set": {"password": auth.hash_password(new)}})
    keep = auth._digest(session_token) if session_token else None
    db.sessions.delete_many({"user_id": user["_id"], **({"token_hash": {"$ne": keep}} if keep else {})})


def get_photo(user: dict) -> str:
    doc = database().users.find_one({"_id": user["_id"]}, {"photo": 1}) or {}
    return doc.get("photo") or ""


def set_photo(user: dict, photo: str, everywhere: bool = False) -> int:
    """The profile photo, put in the CVs at once: every CV with no photo or with the previous profile
    photo (a photo chosen for one CV is kept), or every CV when `everywhere`. Returns how many changed."""
    db = database()
    previous = get_photo(user)
    db.users.update_one({"_id": user["_id"]}, {"$set": {"photo": photo}})
    return _photo_in_resumes(user, photo, previous, everywhere)


def remove_photo(user: dict) -> int:
    """No profile photo any more; the CVs that showed it lose it too (a photo chosen for one CV stays)."""
    previous = get_photo(user)
    database().users.update_one({"_id": user["_id"]}, {"$set": {"photo": ""}})
    return _photo_in_resumes(user, "", previous, False) if previous else 0


def _photo_in_resumes(user: dict, photo: str, previous: str, everywhere: bool) -> int:
    query = {"user_id": user["_id"]}
    if not everywhere:
        same = [{"data.header.photo": ""}, {"data.header.photo": {"$exists": False}}]
        if previous:
            same.append({"data.header.photo": previous})
        query["$or"] = same
    return database().resumes.update_many(query, {"$set": {"data.header.photo": photo,
                                                           "updated_at": datetime.now(timezone.utc)}}).modified_count


# ---------------------------------------------------------------- deletion
def delete_account(user_id):
    """Everything the platform holds about one account."""
    db = database()
    for collection in (db.sessions, db.events, db.resumes):
        collection.delete_many({"user_id": user_id})
    db.profiles.delete_one({"_id": user_id})
    db.shown.delete_one({"_id": user_id})
    db.applications.delete_one({"_id": user_id})
    db.mailboxes.delete_one({"_id": user_id})        # the mailbox access, encrypted
    db.users.delete_one({"_id": user_id})


# ------------------------------------------------------------------ dashboard
def overview(days: int = 30) -> dict:
    """Everything the admin dashboard shows, computed from the database."""
    from collections import Counter

    from src.cv_pipeline.tracker import STATUSES
    db = database()
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    week = now - timedelta(days=7)

    users = list(db.users.find({}, {"password": 0}))
    by_user_events = Counter()
    per_day = {(since + timedelta(days=i)).date().isoformat(): 0 for i in range(days + 1)}
    types = Counter()
    jobs, departements = Counter(), Counter()
    active_7d = set()
    for event in db.events.find({"at": {"$gte": since}}):
        day = event["at"].date().isoformat()
        if day in per_day:
            per_day[day] += 1
        types[event["type"]] += 1
        if event.get("user_id"):
            by_user_events[event["user_id"]] += 1
            if event["at"] >= week:
                active_7d.add(event["user_id"])
        meta = event.get("meta") or {}
        if event["type"] in ("companies", "offers", "skills") and meta.get("target_job"):
            jobs[meta["target_job"].strip().lower()] += 1
        if meta.get("departement"):
            departements[str(meta["departement"])] += 1

    statuses = Counter({s: 0 for s in STATUSES})
    per_user_apps, personalised, total_apps = {}, 0, 0
    for doc in db.applications.find():
        items = doc.get("items") or []
        per_user_apps[doc["_id"]] = len(items)
        for item in items:
            statuses[item.get("status", "envoyée")] += 1
            personalised += bool(item.get("personalised"))
            total_apps += 1
    answered = statuses["entretien"] + statuses["offre"] + statuses["refus"]

    from src.cv_pipeline.feedback import load, summarize
    try:
        feedback = summarize(load())
    except Exception:                                    # noqa: BLE001 - optional
        feedback = {}

    return {
        "users": {"total": len(users), "new_7d": sum(1 for u in users if u.get("created_at") and u["created_at"] >= week),
                  "active_7d": len(active_7d), "admins": sum(1 for u in users if u.get("role") == "admin"),
                  "keep_cv": sum(1 for u in users if u.get("keep_cv"))},
        "sessions_open": db.sessions.count_documents({"expires_at": {"$gt": now}}),
        "activity": {"days": days, "per_day": [{"day": d, "count": c} for d, c in per_day.items()],
                     "by_type": [{"type": t, "label": EVENT_TYPES.get(t, t), "count": c}
                                 for t, c in types.most_common()]},
        "applications": {"total": total_apps, "personalised": personalised,
                         "by_status": dict(statuses), "answered": answered,
                         "answer_rate": round(answered / total_apps, 3) if total_apps else None},
        "top_jobs": [{"name": j, "count": c} for j, c in jobs.most_common(8)],
        "top_departements": [{"name": d, "count": c} for d, c in departements.most_common(8)],
        "feedback": feedback,
        "people": [{"id": str(u["_id"]), "email": u["email"], "name": u.get("name", ""),
                    "role": u.get("role", "student"),
                    "created_at": u["created_at"].isoformat() if u.get("created_at") else None,
                    "last_login": u["last_login"].isoformat() if u.get("last_login") else None,
                    "events": by_user_events.get(u["_id"], 0),
                    "applications": per_user_apps.get(u["_id"], 0)}
                   for u in sorted(users, key=lambda u: u.get("created_at") or now, reverse=True)],
    }


def recent_events(limit: int = 60) -> list:
    db = database()
    events = list(db.events.find().sort("at", -1).limit(limit))
    emails = {u["_id"]: u["email"] for u in db.users.find(
        {"_id": {"$in": [e["user_id"] for e in events if e.get("user_id")]}}, {"email": 1})}
    return [{"type": e["type"], "label": EVENT_TYPES.get(e["type"], e["type"]),
             "at": e["at"].isoformat(), "user": emails.get(e.get("user_id"), "—"),
             "meta": e.get("meta") or {}} for e in events]
