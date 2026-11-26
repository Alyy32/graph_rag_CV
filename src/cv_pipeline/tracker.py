"""The student's applications, from the first email to the answer.

Sending twenty spontaneous applications is the easy half; the other half is
knowing, three weeks later, which company answered, which one to chase and
which one said no. This keeps that list.

An application is recorded when the student sends a letter from the
Entreprises tab, or marks one as sent. Each has a status and a dated history:

    envoyée -> relancée -> entretien -> offre
    (and, from any step: refus, abandonnée)

A company that has not answered FOLLOW_UP_DAYS after the last email is due a
follow-up, at most MAX_FOLLOW_UPS times; the follow-up email is drafted from
what was recorded (company, job, date sent), nothing else.

Stored locally in data/platform/applications.json, which git ignores: it is the
student's own record, with the letters they sent, and stays on their machine.
It is written to a temporary file and then renamed, so a crash mid-write
cannot leave half a file.
"""
from __future__ import annotations

import json
import os
import unicodedata
import re
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APPLICATIONS = ROOT / "data" / "platform" / "applications.json"
STATUSES = ("envoyée", "relancée", "entretien", "offre", "refus", "abandonnée")
OPEN = ("envoyée", "relancée")          # still waiting for an answer
FOLLOW_UP_DAYS = 10
MAX_FOLLOW_UPS = 2
MAX_LETTER = 4000
MAX_NOTE = 300


def _key(siren: str, target_job: str) -> str:
    job = unicodedata.normalize("NFKD", target_job or "").encode("ascii", "ignore").decode()
    return f"{siren}:{re.sub(r'[^a-z0-9]+', '-', job.lower()).strip('-')}"


def _day(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


class Tracker:
    def __init__(self, path: Path | str = APPLICATIONS):
        self.path = Path(path)
        self.items: dict = {}
        if self.path.exists():
            try:
                self.items = json.loads(self.path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                # keep the damaged file for inspection rather than overwrite it
                self.path.replace(self.path.with_suffix(".damaged.json"))
                self.items = {}

    # ---------------------------------------------------------------- storage
    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.items, ensure_ascii=False, indent=1),
                             encoding="utf-8")
        os.replace(temporary, self.path)

    # ---------------------------------------------------------------- changes
    def record(self, company: dict, target_job: str, letter: str = "",
               when=None, personalised: bool = False) -> dict:
        """Record an application sent to this company for this job.

        Sending again to the same company for the same job is not a second
        application: it is noted in the history, and the date sent is kept.
        """
        today = _day(when or date.today())
        siren = str(company.get("siren") or company.get("email") or company.get("name"))
        key = _key(siren, target_job)
        item = self.items.get(key)
        if item is None:
            item = self.items[key] = {
                "id": key, "siren": siren, "name": company.get("name", ""),
                "city": company.get("city", ""), "email": company.get("email", ""),
                "website": company.get("website", ""), "target_job": target_job,
                "sent": today.isoformat(), "status": "envoyée", "follow_ups": 0,
                "personalised": personalised, "letter": (letter or "")[:MAX_LETTER],
                "history": [{"date": today.isoformat(), "status": "envoyée",
                             "note": "lettre personnalisée" if personalised else "lettre standard"}]}
        else:
            item["history"].append({"date": today.isoformat(), "status": item["status"],
                                    "note": "e-mail renvoyé"})
            if letter:
                item["letter"] = letter[:MAX_LETTER]
        self.save()
        return item

    def update(self, key: str, status: str, note: str = "", when=None) -> dict:
        if key not in self.items:
            raise KeyError(key)
        if status not in STATUSES:
            raise ValueError(f"statut inconnu : {status}")
        today = _day(when or date.today())
        item = self.items[key]
        if status == "relancée":
            item["follow_ups"] = item.get("follow_ups", 0) + 1
        item["status"] = status
        item["history"].append({"date": today.isoformat(), "status": status,
                                "note": (note or "").strip()[:MAX_NOTE]})
        self.save()
        return item

    def remove(self, key: str):
        self.items.pop(key, None)
        self.save()

    # ---------------------------------------------------------------- reading
    def all(self) -> list:
        return sorted(self.items.values(), key=lambda i: (i["sent"], i["name"]), reverse=True)

    @staticmethod
    def last_contact(item: dict) -> date:
        """The last time the student wrote: the first email or a follow-up."""
        dates = [h["date"] for h in item["history"] if h["status"] in OPEN]
        return _day(max(dates) if dates else item["sent"])

    def follow_up_on(self, item: dict) -> date | None:
        if item["status"] not in OPEN or item.get("follow_ups", 0) >= MAX_FOLLOW_UPS:
            return None
        return self.last_contact(item) + timedelta(days=FOLLOW_UP_DAYS)

    def due(self, today=None) -> list:
        today = _day(today or date.today())
        return [i for i in self.all()
                if (on := self.follow_up_on(i)) is not None and on <= today]

    def summary(self, today=None) -> dict:
        counts = {status: 0 for status in STATUSES}
        for item in self.items.values():
            counts[item["status"]] += 1
        answered = sum(counts[s] for s in ("entretien", "offre", "refus"))
        total = len(self.items)
        return {"total": total, "by_status": counts, "due": len(self.due(today)),
                "answered": answered,
                "answer_rate": round(answered / total, 3) if total else None}


# ------------------------------------------------------------------ follow-up
def follow_up_body(item: dict) -> str:
    sent = _day(item["sent"]).strftime("%d/%m/%Y")
    return (f"Madame, Monsieur,\n\n"
            f"Le {sent}, je vous ai adressé ma candidature spontanée pour un stage "
            f"en tant que {item['target_job']}. Je me permets de revenir vers vous, "
            f"car votre entreprise m'intéresse toujours vivement.\n\n"
            f"Je reste à votre disposition pour un échange et peux vous renvoyer mon CV "
            f"si besoin.\n\n"
            f"Je vous prie d'agréer, Madame, Monsieur, mes salutations distinguées.\n")


def follow_up_mailto(item: dict) -> str:
    query = urllib.parse.urlencode(
        {"subject": f"Relance — candidature spontanée — {item['target_job']}",
         "body": follow_up_body(item)}, quote_via=urllib.parse.quote)
    return f"mailto:{item['email']}?{query}"
