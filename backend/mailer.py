"""Sending e-mail from the platform: password resets, and applications from the mailbox.

Any SMTP server works (free choices: a Gmail account with an app password, Brevo, Mailjet...),
configured in .env:

    SMTP_HOST=smtp.gmail.com
    SMTP_PORT=587                 # 587 STARTTLS (default) or 465 SSL
    SMTP_USER=adresse@gmail.com
    SMTP_PASSWORD=mot-de-passe-d-application
    SMTP_FROM=Orientation <adresse@gmail.com>

Without SMTP_HOST nothing leaves the machine: the message is written to the server log instead
(enough to try every flow locally), and send() says so.
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

log = logging.getLogger("mailer")


def configured() -> bool:
    return bool(os.environ.get("SMTP_HOST"))


def sender() -> str:
    return os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER") or "Orientation <no-reply@localhost>"


def send(to: str, subject: str, text: str, reply_to: str | None = None, from_name: str | None = None,
         attachments: list[tuple[str, bytes, str]] | None = None) -> dict:
    """Send one message. Returns {"sent": bool, "logged": bool, "message_id": str}.
    `attachments`: (file name, bytes, MIME type) — e.g. the student's CV as a PDF."""
    msg = EmailMessage()
    base = sender()
    if from_name and "<" in base:
        msg["From"] = formataddr((from_name, base.split("<", 1)[1].rstrip(">").strip()))
    else:
        msg["From"] = base
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["Message-ID"] = make_msgid(domain=(base.split("@")[-1].rstrip(">") or "localhost"))
    msg.set_content(text)
    for name, data, mime in attachments or []:
        main, _, sub = mime.partition("/")
        msg.add_attachment(data, maintype=main or "application", subtype=sub or "octet-stream", filename=name)
    if not configured():
        log.warning("SMTP not configured: message to %s NOT sent.\nSubject: %s\n%s", to, subject, text)
        return {"sent": False, "logged": True, "message_id": msg["Message-ID"]}
    host, port = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587"))
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=20) as smtp:
            if user:
                smtp.login(user, password or "")
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls(context=context)
            if user:
                smtp.login(user, password or "")
            smtp.send_message(msg)
    return {"sent": True, "logged": False, "message_id": msg["Message-ID"]}
