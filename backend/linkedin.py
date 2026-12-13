"""Sign in with LinkedIn (OpenID Connect): the official way, and the only data LinkedIn gives.

LinkedIn hands a site the student's name, e-mail and profile photo -- nothing of
their experience or education, which LinkedIn keeps for its paid partners. So this
is for getting started in one click: the account is opened (or the existing one
with the same e-mail), and the name and photo fill the student's new CVs. The
rest of the CV comes from the student (by talking to the assistant, a CV, a
LinkedIn PDF...).

Setup, once (free): create an app on https://www.linkedin.com/developers/apps,
add the product "Sign In with LinkedIn using OpenID Connect", and the redirect URL
<PUBLIC_URL>/api/auth/linkedin/callback; then put in .env:
    LINKEDIN_CLIENT_ID=...    LINKEDIN_CLIENT_SECRET=...
    PUBLIC_URL=http://localhost:8000      (the address students open)
"""
from __future__ import annotations

import os
import secrets
import urllib.parse
from datetime import datetime, timezone

AUTHORIZE = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO = "https://api.linkedin.com/v2/userinfo"
SCOPES = "openid profile email"
STATE_COOKIE = "og_linkedin_state"
STATE_SECONDS = 600
TIMEOUT = 15


class LinkedInError(RuntimeError):
    pass


def enabled() -> bool:
    return bool(os.environ.get("LINKEDIN_CLIENT_ID", "").strip() and os.environ.get("LINKEDIN_CLIENT_SECRET", "").strip())


def redirect_uri() -> str:
    base = os.environ.get("PUBLIC_URL", "http://localhost:8000").strip().rstrip("/")
    return f"{base}/api/auth/linkedin/callback"


def new_state() -> str:
    """A random value kept in a cookie and sent to LinkedIn: the answer must bring it back."""
    return secrets.token_urlsafe(24)


def authorize_url(state: str) -> str:
    return AUTHORIZE + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": os.environ["LINKEDIN_CLIENT_ID"].strip(),
        "redirect_uri": redirect_uri(), "state": state, "scope": SCOPES})


def profile(code: str, post=None, get=None) -> dict:
    """The code LinkedIn sent back -> {sub, name, email, email_verified, picture}."""
    import httpx
    post = post or (lambda url, data: httpx.post(url, data=data, timeout=TIMEOUT))
    get = get or (lambda url, headers: httpx.get(url, headers=headers, timeout=TIMEOUT))
    token = post(TOKEN, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
                         "client_id": os.environ["LINKEDIN_CLIENT_ID"].strip(),
                         "client_secret": os.environ["LINKEDIN_CLIENT_SECRET"].strip()})
    if token.status_code != 200:
        raise LinkedInError(f"LinkedIn a refusé la connexion ({token.status_code}).")
    access = token.json().get("access_token")
    info = get(USERINFO, {"Authorization": f"Bearer {access}"})
    if info.status_code != 200:
        raise LinkedInError(f"Profil LinkedIn illisible ({info.status_code}).")
    return info.json()


def photo_of(url: str, get=None) -> str:
    """The profile photo as the CV's own format (square JPEG data URL), or ''."""
    if not url:
        return ""
    import httpx

    from src.cv_pipeline.resume import photo_data_url
    get = get or (lambda u: httpx.get(u, timeout=TIMEOUT, follow_redirects=True))
    try:
        answer = get(url)
        return photo_data_url(answer.content) if answer.status_code == 200 else ""
    except Exception:                                    # noqa: BLE001 - a photo is a nicety
        return ""


def account_for(info: dict, photo: str = "") -> tuple[dict, bool]:
    """The platform account for this LinkedIn profile: the one with the same verified
    e-mail, else a new one (no password: it signs in through LinkedIn). (user, created)."""
    from backend.accounts import database
    from backend.auth import admin_emails
    email = str(info.get("email") or "").strip().lower()
    if not email or info.get("email_verified") is False:
        raise LinkedInError("LinkedIn n'a pas donné d'adresse e-mail vérifiée.")
    users = database().users
    found = {"linkedin": {"sub": info.get("sub", ""), "linked_at": datetime.now(timezone.utc)},
             "last_login": datetime.now(timezone.utc)}
    if photo:
        found["photo"] = photo
    user = users.find_one({"email": email})
    if user:
        update = dict(found)
        if not user.get("name") and info.get("given_name"):
            update["name"] = str(info["given_name"])[:80]
        if info.get("name"):
            update["full_name"] = str(info["name"])[:120]
        users.update_one({"_id": user["_id"]}, {"$set": update})
        return users.find_one({"_id": user["_id"]}), False
    user = {"email": email, "name": str(info.get("given_name") or "")[:80], "full_name": str(info.get("name") or "")[:120],
            "password": "", "role": "admin" if email in admin_emails() else "student", "keep_cv": False,
            "created_at": datetime.now(timezone.utc), **found}
    user["_id"] = users.insert_one(user).inserted_id
    return user, True


__all__ = ["enabled", "authorize_url", "profile", "photo_of", "account_for", "new_state", "STATE_COOKIE"]
