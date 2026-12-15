"""The student's own mailbox, connected to the platform: spontaneous applications leave from their
address, and the platform's "Messagerie" shows only the threads of those applications.

Three kinds of mailbox, one interface (send, thread, from_companies):
  * gmail    — "Se connecter avec Google" (OAuth 2.0, Gmail API, scopes gmail.send + gmail.readonly);
  * outlook  — "Se connecter avec Microsoft" (OAuth 2.0, Microsoft Graph, Mail.Send + Mail.Read):
               Outlook.com, Hotmail, Microsoft 365 (many universities);
  * imap     — any other mailbox (university Zimbra / ENT, Yahoo, Orange, Free, La Poste...) with its
               address and an app password, over IMAP (reading) and SMTP (sending).

Nothing else of the mailbox is ever listed: a thread is read only when an application holds its id
(it was sent from here), or a message whose sender is a company the student applied to.
What lets the platform in (a refresh token, or the IMAP password) is stored encrypted (Fernet,
key MAIL_TOKEN_KEY in .env, created on first use); disconnecting revokes or deletes it.

One-time setup, in .env and in the providers' consoles:
  Google  — GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET; Gmail API enabled; consent screen with the
            gmail.send and gmail.readonly scopes, the student as test user; redirect URI
            <site>/api/mail/google/callback.
  Microsoft — MICROSOFT_CLIENT_ID / MICROSOFT_CLIENT_SECRET from an Azure "App registration"
            (free), account types "any organisation + personal Microsoft accounts", delegated
            permissions Mail.Send, Mail.Read, offline_access; redirect URI <site>/api/mail/microsoft/callback.
"""
from __future__ import annotations

import base64
import email
import imaplib
import os
import re
import smtplib
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr, parsedate_to_datetime
from html import unescape
from pathlib import Path

import httpx

from backend.db import database

ENV = Path(__file__).resolve().parents[1] / ".env"
_access: dict = {}                                   # user id -> (access token, expiry)

GOOGLE = {"auth": "https://accounts.google.com/o/oauth2/v2/auth", "token": "https://oauth2.googleapis.com/token",
          "scopes": "openid email https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
          "id": "GOOGLE_CLIENT_ID", "secret": "GOOGLE_CLIENT_SECRET"}
MICROSOFT = {"auth": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
             "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
             "scopes": "openid email offline_access https://graph.microsoft.com/User.Read https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/Mail.Read",
             "id": "MICROSOFT_CLIENT_ID", "secret": "MICROSOFT_CLIENT_SECRET"}
OAUTH = {"gmail": GOOGLE, "outlook": MICROSOFT}
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
GRAPH = "https://graph.microsoft.com/v1.0/me"

# servers of the common mailboxes: the student only types the address and the app password
IMAP_PRESETS = {
    "gmail.com": ("imap.gmail.com", "smtp.gmail.com", 587), "googlemail.com": ("imap.gmail.com", "smtp.gmail.com", 587),
    "outlook.com": ("outlook.office365.com", "smtp.office365.com", 587), "hotmail.com": ("outlook.office365.com", "smtp.office365.com", 587),
    "hotmail.fr": ("outlook.office365.com", "smtp.office365.com", 587), "live.fr": ("outlook.office365.com", "smtp.office365.com", 587),
    "yahoo.com": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com", 465), "yahoo.fr": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com", 465),
    "orange.fr": ("imap.orange.fr", "smtp.orange.fr", 465), "wanadoo.fr": ("imap.orange.fr", "smtp.orange.fr", 465),
    "free.fr": ("imap.free.fr", "smtp.free.fr", 465), "laposte.net": ("imap.laposte.net", "smtp.laposte.net", 465),
    "icloud.com": ("imap.mail.me.com", "smtp.mail.me.com", 587), "gmx.fr": ("imap.gmx.net", "mail.gmx.net", 587),
}


class MailError(RuntimeError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ================================================================== storage (encrypted)
def _fernet():
    from cryptography.fernet import Fernet
    key = os.environ.get("MAIL_TOKEN_KEY")
    if not key:
        key = Fernet.generate_key().decode()
        os.environ["MAIL_TOKEN_KEY"] = key
        try:                                         # kept for the next start; .env is git-ignored
            with ENV.open("a", encoding="utf-8") as f:
                f.write(f"\nMAIL_TOKEN_KEY={key}\n")
        except OSError:
            pass
    return Fernet(key.encode())


def _seal(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def _open(text: str) -> str:
    return _fernet().decrypt(text.encode()).decode()


def store(user_id, provider: str, address: str, secret: str, **extra):
    database().mailboxes.update_one({"_id": user_id}, {"$set": {
        "provider": provider, "address": address.lower(), "secret": _seal(secret),
        "connected_at": datetime.now(timezone.utc), **extra}}, upsert=True)
    _access.pop(str(user_id), None)


def _box(user_id) -> dict:
    box = database().mailboxes.find_one({"_id": user_id})
    if not box:
        raise MailError("Connecte d'abord ta boîte mail.", 409)
    return box


def providers() -> dict:
    """Which ways of connecting this server offers."""
    return {"gmail": bool(os.environ.get(GOOGLE["id"]) and os.environ.get(GOOGLE["secret"])),
            "outlook": bool(os.environ.get(MICROSOFT["id"]) and os.environ.get(MICROSOFT["secret"])),
            "imap": True}


def status(user_id) -> dict:
    box = database().mailboxes.find_one({"_id": user_id})
    return {"connected": bool(box), "provider": box["provider"] if box else "", "address": box["address"] if box else "",
            "providers": providers()}


def disconnect(user_id):
    box = database().mailboxes.find_one({"_id": user_id})
    if box and box["provider"] == "gmail":
        try:
            httpx.post("https://oauth2.googleapis.com/revoke", params={"token": _open(box["secret"])}, timeout=10)
        except Exception:                            # noqa: BLE001 - deleted here even if Google is unreachable
            pass
    database().mailboxes.delete_one({"_id": user_id})
    _access.pop(str(user_id), None)


# ================================================================== OAuth (Gmail, Outlook)
def oauth_url(provider: str, redirect: str, state: str, hint: str = "") -> str:
    from urllib.parse import urlencode
    cfg = OAUTH[provider]
    params = {"client_id": os.environ.get(cfg["id"], ""), "redirect_uri": redirect, "response_type": "code",
              "scope": cfg["scopes"], "state": state, "prompt": "consent"}
    if provider == "gmail":
        params.update(access_type="offline", include_granted_scopes="true")
    if hint and _hint_fits(provider, hint):
        params["login_hint"] = hint
    return cfg["auth"] + "?" + urlencode(params)


# the account's address is offered to the provider's sign-in only when it can be one of its mailboxes:
# a Gmail address typed into Microsoft's box would only be in the way
MICROSOFT_DOMAINS = ("outlook.", "hotmail.", "live.", "msn.com")


def _hint_fits(provider: str, address: str) -> bool:
    domain = address.rsplit("@", 1)[-1].lower()
    if provider == "outlook":
        return domain.startswith(MICROSOFT_DOMAINS)
    return True                                       # Google accounts can use any address


def oauth_finish(user_id, provider: str, code: str, redirect: str) -> str:
    """Trade the code for a refresh token, store it, return the mailbox address."""
    cfg = OAUTH[provider]
    answer = httpx.post(cfg["token"], timeout=15, data={
        "code": code, "client_id": os.environ.get(cfg["id"], ""), "client_secret": os.environ.get(cfg["secret"], ""),
        "redirect_uri": redirect, "grant_type": "authorization_code", **({"scope": cfg["scopes"]} if provider == "outlook" else {})}).json()
    if "refresh_token" not in answer:
        raise MailError("Le fournisseur n'a pas donné l'accès demandé : réessaie et accepte toutes les autorisations.")
    headers = {"Authorization": f"Bearer {answer['access_token']}"}
    if provider == "gmail":
        address = httpx.get(f"{GMAIL}/profile", headers=headers, timeout=15).json().get("emailAddress", "")
    else:
        me = httpx.get(GRAPH, headers=headers, timeout=15).json()
        address = me.get("mail") or me.get("userPrincipalName", "")
    if not address:
        raise MailError("Adresse de la boîte introuvable.")
    store(user_id, provider, address, answer["refresh_token"])
    _access[str(user_id)] = (answer["access_token"], time.time() + int(answer.get("expires_in", 3000)))
    return address


def _token(box: dict) -> str:
    cached = _access.get(str(box["_id"]))
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    cfg = OAUTH[box["provider"]]
    answer = httpx.post(cfg["token"], timeout=15, data={
        "client_id": os.environ.get(cfg["id"], ""), "client_secret": os.environ.get(cfg["secret"], ""),
        "refresh_token": _open(box["secret"]), "grant_type": "refresh_token"}).json()
    if "access_token" not in answer:
        database().mailboxes.delete_one({"_id": box["_id"]})
        raise MailError("Ton fournisseur a retiré l'accès à ta boîte : reconnecte-la.", 409)
    if answer.get("refresh_token"):                    # Microsoft rotates it
        database().mailboxes.update_one({"_id": box["_id"]}, {"$set": {"secret": _seal(answer["refresh_token"])}})
    _access[str(box["_id"])] = (answer["access_token"], time.time() + int(answer.get("expires_in", 3000)))
    return answer["access_token"]


def _api(box: dict, method: str, url: str, **kwargs) -> httpx.Response:
    r = httpx.request(method, url, headers={"Authorization": f"Bearer {_token(box)}", **kwargs.pop("headers", {})}, timeout=30, **kwargs)
    if r.status_code >= 400:
        raise MailError(f"La boîte mail a refusé l'opération ({r.status_code}).", 502)
    return r


# ================================================================== IMAP / SMTP (any other mailbox)
def imap_servers(address: str, imap_host: str = "", smtp_host: str = "", smtp_port: int = 0) -> tuple[str, str, int]:
    domain = address.split("@")[-1].lower()
    preset = IMAP_PRESETS.get(domain)
    if imap_host and smtp_host:
        return imap_host, smtp_host, smtp_port or 587
    if preset:
        return preset
    raise MailError("Indique les serveurs IMAP et SMTP de ta boîte (dans ses réglages, ou sur le site de ton école).")


def imap_connect(user_id, address: str, password: str, imap_host: str = "", smtp_host: str = "", smtp_port: int = 0):
    """Check the address and the app password on both servers, then store them (the password encrypted)."""
    imap_host, smtp_host, smtp_port = imap_servers(address, imap_host, smtp_host, smtp_port)
    try:
        with imaplib.IMAP4_SSL(imap_host, timeout=20) as m:
            m.login(address, password)
        _smtp(smtp_host, smtp_port, address, password, None)
    except (imaplib.IMAP4.error, smtplib.SMTPAuthenticationError):
        raise MailError("Connexion refusée : vérifie l'adresse et le mot de passe d'application.", 401) from None
    except OSError:
        raise MailError("Serveur injoignable : vérifie les adresses IMAP et SMTP.", 502) from None
    store(user_id, "imap", address, password, imap_host=imap_host, smtp_host=smtp_host, smtp_port=smtp_port)


def _smtp(host: str, port: int, user: str, password: str, msg: EmailMessage | None):
    context = ssl.create_default_context()
    smtp = smtplib.SMTP_SSL(host, port, context=context, timeout=25) if port == 465 else smtplib.SMTP(host, port, timeout=25)
    with smtp:
        if port != 465:
            smtp.starttls(context=context)
        smtp.login(user, password)
        if msg is not None:
            smtp.send_message(msg)


def _imap(box: dict) -> imaplib.IMAP4_SSL:
    m = imaplib.IMAP4_SSL(box["imap_host"], timeout=25)
    m.login(box["address"], _open(box["secret"]))
    return m


def _sent_folder(m: imaplib.IMAP4_SSL) -> str:
    _, folders = m.list()
    for raw in folders or []:
        line = raw.decode(errors="replace")
        if "\\Sent" in line:
            return line.rsplit(' "/" ', 1)[-1].rsplit(' "." ', 1)[-1].strip().strip('"')
    for name in ("Sent", "Envoyés", "INBOX.Sent", "Sent Items", "[Gmail]/Sent Mail"):
        if m.select(f'"{name}"', readonly=True)[0] == "OK":
            return name
    return "Sent"


# ================================================================== the common interface
def _mime(sender_name: str, address: str, to: str, subject: str, text: str, attachments, reply_to: str | None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((sender_name, address)) if sender_name else address
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=address.split("@")[-1])
    if reply_to:
        msg["In-Reply-To"] = reply_to
        msg["References"] = reply_to
    msg.set_content(text)
    for name, data, mime in attachments or []:
        main, _, sub = mime.partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return msg


def send(user_id, sender_name: str, to: str, subject: str, text: str,
         attachments: list[tuple[str, bytes, str]] | None = None, thread: str = "", reply_to: str = "") -> dict:
    """Send from the student's mailbox. Returns {"thread": id to find the conversation again, "message_id"}."""
    box = _box(user_id)
    if box["provider"] == "gmail":
        msg = _mime(sender_name, box["address"], to, subject, text, attachments, reply_to or None)
        body = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode(), **({"threadId": thread} if thread else {})}
        sent = _api(box, "POST", f"{GMAIL}/messages/send", json=body).json()
        return {"thread": sent["threadId"], "message_id": msg["Message-ID"]}
    if box["provider"] == "outlook":
        draft = {"subject": subject, "body": {"contentType": "Text", "content": text},
                 "toRecipients": [{"emailAddress": {"address": to}}],
                 "attachments": [{"@odata.type": "#microsoft.graph.fileAttachment", "name": n,
                                  "contentType": mime, "contentBytes": base64.b64encode(d).decode()} for n, d, mime in attachments or []]}
        if reply_to and thread:
            last = _api(box, "GET", f"{GRAPH}/messages", params={"$filter": f"conversationId eq '{thread}'", "$top": "1",
                                                                  "$select": "id"}).json().get("value", [])
            if last:
                reply = _api(box, "POST", f"{GRAPH}/messages/{last[0]['id']}/createReply").json()
                _api(box, "PATCH", f"{GRAPH}/messages/{reply['id']}", json={"body": draft["body"], "attachments": draft["attachments"]})
                _api(box, "POST", f"{GRAPH}/messages/{reply['id']}/send")
                return {"thread": thread, "message_id": reply.get("internetMessageId", "")}
        created = _api(box, "POST", f"{GRAPH}/messages", json=draft).json()
        _api(box, "POST", f"{GRAPH}/messages/{created['id']}/send")
        return {"thread": created.get("conversationId", ""), "message_id": created.get("internetMessageId", "")}
    # imap: SMTP sends, a copy goes to the Sent folder, the Message-ID is the thread
    msg = _mime(sender_name, box["address"], to, subject, text, attachments, reply_to or None)
    try:
        _smtp(box["smtp_host"], int(box.get("smtp_port", 587)), box["address"], _open(box["secret"]), msg)
    except smtplib.SMTPAuthenticationError:
        raise MailError("Ta boîte a refusé l'envoi : reconnecte-la avec un mot de passe d'application valide.", 401) from None
    try:
        with _imap(box) as m:
            m.append(f'"{_sent_folder(m)}"', "\\Seen", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
    except Exception:                                # noqa: BLE001 - sent anyway; only the copy is missing
        pass
    return {"thread": thread or msg["Message-ID"], "message_id": msg["Message-ID"]}


def _clean_text(plain: str, html: str) -> str:
    if plain:
        return plain.strip()
    html = re.sub(r"(?is)<(script|style).*?</\1>", "", html or "")
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", html)
    return unescape(re.sub(r"<[^>]+>", "", html)).strip()


def _when(value: str, fallback: datetime | None = None) -> str:
    try:
        return parsedate_to_datetime(value).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return (fallback or datetime.now(timezone.utc)).isoformat()


def _from_rfc822(raw: bytes, own: str, uid: str) -> dict:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    plain = html = ""
    files = []
    for part in msg.walk():
        if part.get_filename():
            files.append(part.get_filename())
        elif part.get_content_type() == "text/plain" and not plain:
            plain = part.get_content()
        elif part.get_content_type() == "text/html" and not html:
            html = part.get_content()
    text = _clean_text(plain, html)
    return {"id": uid, "from": str(msg.get("From", "")), "to": str(msg.get("To", "")), "subject": str(msg.get("Subject", "")),
            "date": _when(str(msg.get("Date", ""))), "mine": parseaddr(str(msg.get("From", "")))[1].lower() == own,
            "snippet": re.sub(r"\s+", " ", text)[:160], "text": text[:20000], "files": files,
            "message_id": str(msg.get("Message-ID", "")), "unread": False}


def thread(user_id, thread_id: str) -> list[dict]:
    """Every message of one application's conversation, oldest first."""
    box = _box(user_id)
    own = box["address"]
    if box["provider"] == "gmail":
        data = _api(box, "GET", f"{GMAIL}/threads/{thread_id}", params={"format": "full"}).json()
        out = []
        for m in data.get("messages", []):
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            plain, html, files, stack = "", "", [], [m.get("payload", {})]
            while stack:
                part = stack.pop(0)
                if part.get("filename"):
                    files.append(part["filename"])
                data_b64 = part.get("body", {}).get("data")
                if data_b64 and not part.get("filename"):
                    content = base64.urlsafe_b64decode(data_b64 + "=" * (-len(data_b64) % 4)).decode("utf-8", "replace")
                    if part.get("mimeType") == "text/plain" and not plain:
                        plain = content
                    elif part.get("mimeType") == "text/html" and not html:
                        html = content
                stack.extend(part.get("parts", []) or [])
            text = _clean_text(plain, html)
            out.append({"id": m["id"], "from": h.get("from", ""), "to": h.get("to", ""), "subject": h.get("subject", ""),
                        "date": _when(h.get("date", "")), "mine": parseaddr(h.get("from", ""))[1].lower() == own,
                        "snippet": unescape(m.get("snippet", "")), "text": text[:20000], "files": files,
                        "message_id": h.get("message-id", ""), "unread": "UNREAD" in m.get("labelIds", [])})
        return out
    if box["provider"] == "outlook":
        items = _api(box, "GET", f"{GRAPH}/messages", params={
            "$filter": f"conversationId eq '{thread_id}'", "$top": "30",
            "$select": "id,subject,from,toRecipients,receivedDateTime,bodyPreview,body,hasAttachments,internetMessageId,isRead"}).json().get("value", [])
        out = []
        for m in sorted(items, key=lambda x: x.get("receivedDateTime", "")):
            sender = (m.get("from") or {}).get("emailAddress", {})
            body = m.get("body", {})
            text = _clean_text(body.get("content", "") if body.get("contentType") == "text" else "", body.get("content", "") if body.get("contentType") == "html" else "")
            out.append({"id": m["id"], "from": f"{sender.get('name', '')} <{sender.get('address', '')}>", "subject": m.get("subject", ""),
                        "to": ", ".join(r["emailAddress"]["address"] for r in m.get("toRecipients", [])),
                        "date": m.get("receivedDateTime", ""), "mine": sender.get("address", "").lower() == own,
                        "snippet": m.get("bodyPreview", ""), "text": text[:20000], "files": ["pièce jointe"] if m.get("hasAttachments") else [],
                        "message_id": m.get("internetMessageId", ""), "unread": not m.get("isRead", True)})
        return out
    # imap: the sent message and everything that answers it, in the inbox and the sent folder
    out, seen = [], set()
    with _imap(box) as m:
        for folder in ("INBOX", _sent_folder(m)):
            if m.select(f'"{folder}"', readonly=True)[0] != "OK":
                continue
            mid = thread_id.strip()
            _, found = m.search(None, f'(OR OR HEADER Message-ID "{mid}" HEADER In-Reply-To "{mid}" HEADER References "{mid}")')
            for num in (found[0] or b"").split()[-30:]:
                _, data = m.fetch(num, "(RFC822)")
                item = _from_rfc822(data[0][1], own, f"{folder}:{num.decode()}")
                if item["message_id"] not in seen:
                    seen.add(item["message_id"])
                    out.append(item)
    return sorted(out, key=lambda x: x["date"])


def from_companies(user_id, addresses: list[str], days: int = 180) -> list[dict]:
    """Messages received from these companies' addresses (or domains, for company domains), recent first:
    the replies sent outside the original conversation."""
    box = _box(user_id)
    own = box["address"]
    addresses = sorted({a.lower() for a in addresses if "@" in a})[:40]
    if not addresses:
        return []
    free = re.compile(r"@(gmail|googlemail|yahoo|hotmail|outlook|live|orange|wanadoo|free|laposte|icloud|gmx)\.")
    domains = sorted({a.split("@")[1] for a in addresses if not free.search(a)})
    if box["provider"] == "gmail":
        terms = " OR ".join(addresses + [f"@{d}" for d in domains])
        refs = _api(box, "GET", f"{GMAIL}/messages", params={"q": f"from:({terms}) newer_than:{days}d", "maxResults": 40}).json().get("messages", [])
        out = []
        for ref in refs:
            m = _api(box, "GET", f"{GMAIL}/messages/{ref['id']}", params={"format": "metadata", "metadataHeaders": ["From", "To", "Subject", "Date", "Message-ID"]}).json()
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            out.append({"id": m["id"], "thread": m.get("threadId"), "from": h.get("from", ""), "subject": h.get("subject", ""),
                        "date": _when(h.get("date", "")), "mine": False, "snippet": unescape(m.get("snippet", "")),
                        "unread": "UNREAD" in m.get("labelIds", []), "message_id": h.get("message-id", "")})
        return out
    since = datetime.now(timezone.utc) - timedelta(days=days)
    if box["provider"] == "outlook":
        out = []
        for a in addresses[:15]:
            items = _api(box, "GET", f"{GRAPH}/messages", params={
                "$filter": f"from/emailAddress/address eq '{a}' and receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}",
                "$top": "10", "$select": "id,conversationId,subject,from,receivedDateTime,bodyPreview,internetMessageId,isRead"}).json().get("value", [])
            for m in items:
                sender = (m.get("from") or {}).get("emailAddress", {})
                out.append({"id": m["id"], "thread": m.get("conversationId"), "from": f"{sender.get('name', '')} <{sender.get('address', '')}>",
                            "subject": m.get("subject", ""), "date": m.get("receivedDateTime", ""), "mine": False,
                            "snippet": m.get("bodyPreview", ""), "unread": not m.get("isRead", True), "message_id": m.get("internetMessageId", "")})
        return out
    out = []
    with _imap(box) as m:
        if m.select("INBOX", readonly=True)[0] == "OK":
            for a in addresses[:20] + [f"@{d}" for d in domains[:10]]:
                _, found = m.search(None, f'(FROM "{a}" SINCE {since.strftime("%d-%b-%Y")})')
                for num in (found[0] or b"").split()[-10:]:
                    _, data = m.fetch(num, "(RFC822.HEADER)")
                    msg = email.message_from_bytes(data[0][1], policy=email.policy.default)
                    out.append({"id": f"INBOX:{num.decode()}", "thread": "", "from": str(msg.get("From", "")),
                                "subject": str(msg.get("Subject", "")), "date": _when(str(msg.get("Date", ""))), "mine": False,
                                "snippet": "", "unread": False, "message_id": str(msg.get("Message-ID", ""))})
    return out


def message(user_id, message_ref: str) -> dict:
    """One message found by from_companies, in full (for the reading pane)."""
    box = _box(user_id)
    own = box["address"]
    if box["provider"] == "imap":
        folder, _, num = message_ref.partition(":")
        with _imap(box) as m:
            m.select(f'"{folder}"', readonly=True)
            _, data = m.fetch(num.encode(), "(RFC822)")
            return _from_rfc822(data[0][1], own, message_ref)
    if box["provider"] == "gmail":
        m = _api(box, "GET", f"{GMAIL}/messages/{message_ref}", params={"format": "full"}).json()
        return thread(user_id, m["threadId"])[-1] if m.get("threadId") else {}
    m = _api(box, "GET", f"{GRAPH}/messages/{message_ref}", params={"$select": "id,subject,from,receivedDateTime,body,bodyPreview,internetMessageId"}).json()
    body, sender = m.get("body", {}), (m.get("from") or {}).get("emailAddress", {})
    return {"id": m["id"], "from": f"{sender.get('name', '')} <{sender.get('address', '')}>", "subject": m.get("subject", ""),
            "date": m.get("receivedDateTime", ""), "mine": False, "snippet": m.get("bodyPreview", ""), "files": [],
            "text": _clean_text("", body.get("content", "")) if body.get("contentType") == "html" else body.get("content", ""),
            "message_id": m.get("internetMessageId", "")}
