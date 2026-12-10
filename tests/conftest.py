"""Shared fixtures: a throwaway MongoDB database for the account tests.

Each test gets its own database (orientation_test_<random>), dropped at the
end, so the real accounts are never touched. Without a reachable MongoDB the
tests that need it are skipped, not failed.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("WARM_UP", "0")
os.environ.setdefault("SIRENE_AUTO_UPDATE", "0")  # no INSEE calls from tests
os.environ.setdefault("WIKIDATA", "0")          # no network calls to Wikidata from tests


@pytest.fixture
def mongo(monkeypatch):
    from backend import db
    name = f"orientation_test_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("MONGODB_DATABASE", name)
    monkeypatch.setenv("ADMIN_EMAILS", "admin@test.fr")
    db.reset()
    try:
        database = db.database()
        database.client.admin.command("ping")
    except Exception as problem:                         # noqa: BLE001 - environment, not code
        db.reset()
        pytest.skip(f"MongoDB unreachable: {type(problem).__name__}")
    from backend import auth
    auth._failures.clear()
    yield database
    database.client.drop_database(name)
    db.reset()
