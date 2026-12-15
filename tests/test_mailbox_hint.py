"""The sign-in of a mailbox is pre-filled with the account's address only when it can be that mailbox."""
from urllib.parse import parse_qs, urlparse

from backend import mailbox


def _hint(provider: str, address: str):
    query = parse_qs(urlparse(mailbox.oauth_url(provider, "http://localhost:8000/cb", "state", address)).query)
    return query.get("login_hint", [None])[0]


def test_microsoft_gets_only_microsoft_addresses():
    assert _hint("outlook", "nasus123@outlook.fr") == "nasus123@outlook.fr"
    assert _hint("outlook", "someone@hotmail.com") == "someone@hotmail.com"
    assert _hint("outlook", "tayebnajjar123@gmail.com") is None


def test_google_gets_the_address():
    assert _hint("gmail", "bennajjar.ali@gmail.com") == "bennajjar.ali@gmail.com"
