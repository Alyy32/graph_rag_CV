"""MongoDB: accounts, sessions, per-user profiles and applications, activity.

The same local database as the CV ingestion (MONGODB_URI / MONGODB_DATABASE in
.env). Collections:

    users          one per account: email, name, role, password hash
    sessions       login sessions; only a hash of the token is stored, and a
                   TTL index deletes them when they expire
    profiles       the student's target job, département, objective -- and
                   the CV text only if the student chose to keep it
    applications   the student's tracked applications (one document per user)
    events         activity, for the admin dashboard: what happened, when,
                   by whom, with safe context (job, département) -- never a CV
"""
from __future__ import annotations

import os
import threading

_client = None
_lock = threading.Lock()


def _env(name: str, default: str = "") -> str:
    from src.cv_pipeline.graph import _load_env
    _load_env()
    return os.environ.get(name, default)


def database():
    """The database, connected on first use; indexes created once."""
    global _client
    with _lock:
        if _client is None:
            from pymongo import MongoClient
            _client = MongoClient(_env("MONGODB_URI", "mongodb://localhost:27017"),
                                  serverSelectionTimeoutMS=3000, tz_aware=True)
            ensure_indexes(_client[_env("MONGODB_DATABASE", "orientation")])
        return _client[_env("MONGODB_DATABASE", "orientation")]


def reset():
    """Forget the connection (tests switch databases)."""
    global _client
    with _lock:
        if _client is not None:
            _client.close()
        _client = None


def ensure_indexes(db):
    from pymongo import ASCENDING, DESCENDING
    db.users.create_index([("email", ASCENDING)], unique=True)
    db.sessions.create_index([("token_hash", ASCENDING)], unique=True)
    db.sessions.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0)
    db.password_resets.create_index([("token_hash", ASCENDING)], unique=True)
    db.password_resets.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0)
    db.events.create_index([("at", DESCENDING)])
    db.events.create_index([("user_id", ASCENDING), ("at", DESCENDING)])
    db.events.create_index([("type", ASCENDING), ("at", DESCENDING)])
