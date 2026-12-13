"""Accounts and sessions.

Passwords are hashed with scrypt (Python's standard library: no extra
dependency), with a random salt per account; a password is never stored,
logged or returned. A session is a random token sent as an HttpOnly cookie --
the page's JavaScript cannot read it -- and only its SHA-256 is stored, so a
copy of the database does not let anyone log in. Sessions expire after 14 days
and MongoDB deletes them by itself (TTL index).

Roles: "student", or "admin" for an email listed in ADMIN_EMAILS in .env. The
first admin is whoever registers with that address; nobody else handles their
password.

Repeated wrong passwords for one address are slowed down: 5 failures in 15
minutes lock that address for the rest of the window.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from backend.db import _env, database

COOKIE = "og_session"
SESSION_DAYS = 14
MIN_PASSWORD = 8
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[A-Za-z]{2,}$")
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}
MAX_FAILURES, WINDOW = 5, 15 * 60
_failures: dict = defaultdict(deque)


class AuthError(ValueError):
    """A message for the student, with the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ passwords
def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    candidate = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), **SCRYPT)
    return hmac.compare_digest(candidate.hex(), digest)


def admin_emails() -> set:
    return {e.strip().lower() for e in _env("ADMIN_EMAILS", "").split(",") if e.strip()}


def public(user: dict) -> dict:
    """What the interface may know about an account."""
    return {"id": str(user["_id"]), "email": user["email"], "name": user.get("name", ""),
            "role": user.get("role", "student"), "keep_cv": bool(user.get("keep_cv")),
            "linkedin": bool(user.get("linkedin")), "has_photo": bool(user.get("photo")),
            "created_at": user["created_at"].isoformat() if user.get("created_at") else None}


# ------------------------------------------------------------------- accounts
def register(email: str, password: str, name: str = "", keep_cv: bool = False) -> dict:
    from pymongo.errors import DuplicateKeyError
    email = (email or "").strip().lower()
    if not EMAIL.match(email):
        raise AuthError("Adresse e-mail invalide.")
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"Le mot de passe doit faire au moins {MIN_PASSWORD} caractères.")
    if password.lower() == email or password.lower() in ("motdepasse", "password", "12345678"):
        raise AuthError("Ce mot de passe est trop facile à deviner.")
    user = {"email": email, "name": (name or "").strip()[:80], "password": hash_password(password),
            "role": "admin" if email in admin_emails() else "student", "keep_cv": bool(keep_cv),
            "created_at": datetime.now(timezone.utc), "last_login": None}
    try:
        user["_id"] = database().users.insert_one(user).inserted_id
    except DuplicateKeyError:
        raise AuthError("Un compte existe déjà avec cette adresse.", 409) from None
    return user


def authenticate(email: str, password: str) -> dict:
    email = (email or "").strip().lower()
    recent = _failures[email]
    now = time.monotonic()
    while recent and now - recent[0] > WINDOW:
        recent.popleft()
    if len(recent) >= MAX_FAILURES:
        raise AuthError("Trop d'essais : réessaie dans quelques minutes.", 429)
    user = database().users.find_one({"email": email})
    # the hash is computed even for an unknown address, so the answer time
    # does not tell which addresses have an account
    ok = verify_password(password or "", user["password"] if user else hash_password("x"))
    if not user or not ok:
        recent.append(now)
        raise AuthError("Adresse ou mot de passe incorrect.", 401)
    recent.clear()
    database().users.update_one({"_id": user["_id"]}, {"$set": {"last_login": datetime.now(timezone.utc)}})
    return user


# ------------------------------------------------------------------- sessions
def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def open_session(user: dict) -> str:
    token = secrets.token_urlsafe(32)
    database().sessions.insert_one({
        "token_hash": _digest(token), "user_id": user["_id"],
        "created_at": datetime.now(timezone.utc),
        "expires_at": datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)})
    return token


def close_session(token: str | None):
    if token:
        database().sessions.delete_one({"token_hash": _digest(token)})


def user_for(token: str | None) -> dict | None:
    if not token:
        return None
    session = database().sessions.find_one({"token_hash": _digest(token)})
    if not session or session["expires_at"] < datetime.now(timezone.utc):
        return None
    return database().users.find_one({"_id": session["user_id"]})


def cookie_settings() -> dict:
    return {"key": COOKIE, "httponly": True, "samesite": "lax", "path": "/",
            "secure": os.environ.get("COOKIE_SECURE", "0") in ("1", "true", "yes"),
            "max_age": SESSION_DAYS * 24 * 3600}
