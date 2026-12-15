"""Translate the interface's sentences (scripts/extract_ui_strings.py) into English and Arabic.

    python scripts/translate_ui.py          -> frontend/public/i18n/en.json, ar.json   ({french: translation})

The platform's own language model does it, 30 sentences at a time. Kept only when the translation has
the same {} placeholders as the French; what fails is asked again (3 tries), then left in French.
Re-running only translates the sentences not done yet (data/i18n/cache.json): add strings, run again.
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.cv_pipeline.graph import _load_env                   # noqa: E402
_load_env()          # .env BEFORE the reasoner is imported: it reads its model there (the remote API, never a local model)
from src.cv_pipeline.reasoner import Reasoner                 # noqa: E402
from src.cv_pipeline.resume_import import _ask_json           # noqa: E402

SOURCE = ROOT / "data" / "i18n" / "strings_fr.json"
CACHE = ROOT / "data" / "i18n" / "cache.json"
OUT = ROOT / "frontend" / "public" / "i18n"
BATCH = 30

SYSTEM = """Tu traduis l'interface d'une plateforme web d'orientation pour étudiants (CV, compétences, entreprises,
candidatures spontanées, messagerie), du français vers l'anglais ("en") et l'arabe standard moderne ("ar").
Règles :
- Garde EXACTEMENT les marqueurs {} (même nombre, même ordre logique), les emojis, les flèches et la ponctuation finale.
- Style d'interface : court, clair, chaleureux. Le français tutoie l'étudiant : en anglais "you" ; en arabe, s'adresser
  directement à l'étudiant (أنت) dans un registre simple et naturel, au masculin générique.
- Ne traduis pas les noms propres et sigles : Orientation, ESCO, SIRENE, INSEE, NAF, ROME, Neo4j, Nemotron, Gmail,
  Outlook, GitHub, Google, Microsoft, IMAP, SMTP, PDF, CV (en arabe : السيرة الذاتية).
- Glossaire : Copilote -> Copilot / المساعد ; Mes compétences -> My skills / مهاراتي ; Où postuler -> Where to apply /
  أين تتقدّم ; Mes candidatures -> My applications / طلباتي ; candidature spontanée -> unsolicited application /
  طلب توظيف تلقائي ; Messagerie -> Mailbox / البريد ; relance -> follow-up / تذكير ; métier visé -> target job /
  المهنة المستهدفة ; stage -> internship / تدريب ; entretien -> interview / مقابلة ; Conseiller -> Advisor / المستشار.
- Un fragment de phrase reste un fragment (il est affiché entre deux mots en gras ou un lien).
Réponds en JSON : {"items": [{"i": <numéro>, "fr": "<la phrase française recopiée telle quelle>", "en": "...", "ar": "..."}]}
avec un élément par phrase, dans l'ordre. Recopie "fr" exactement : il sert à vérifier que chaque traduction va avec sa phrase."""

SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
    "i": {"type": "integer"}, "fr": {"type": "string"}, "en": {"type": "string"}, "ar": {"type": "string"}},
    "required": ["i", "fr", "en", "ar"]}}}, "required": ["items"]}


def ok(french: str, other: str) -> bool:
    return bool(other and other.strip()) and other.count("{}") == french.count("{}")


def translate(batch: list[str]) -> dict:
    reasoner = Reasoner()
    listing = "\n".join(f"{i}. {json.dumps(s, ensure_ascii=False)}" for i, s in enumerate(batch))
    reply = _ask_json(reasoner, SYSTEM, f"Phrases à traduire :\n{listing}", SCHEMA) or {}
    out = {}
    for item in reply.get("items") or []:
        try:
            french = batch[int(item["i"])]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        en, ar = str(item.get("en", "")).strip(), str(item.get("ar", "")).strip()
        # the model's copy of the French must be this sentence: a shifted answer ("J'ai déjà un compte" -> "I applied") is dropped
        if " ".join(str(item.get("fr", "")).split()) != " ".join(french.split()):
            continue
        if ok(french, en) and ok(french, ar):
            out[french] = {"en": en, "ar": ar}
    return out


def main():
    strings = json.loads(SOURCE.read_text(encoding="utf-8"))
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    for attempt in range(3):
        todo = [s for s in strings if s not in cache]
        if not todo:
            break
        batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
        print(f"essai {attempt + 1} : {len(todo)} phrases, {len(batches)} lots", flush=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for n, done in enumerate(pool.map(lambda b: _safe(translate, b), batches), 1):
                cache.update(done)
                CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  lot {n}/{len(batches)} : {len(done)} traduites", flush=True)
    # corrections made by hand win over the model (data/i18n/overrides.json: {french: {"en": ..., "ar": ...}})
    overrides = ROOT / "data" / "i18n" / "overrides.json"
    if overrides.exists():
        for fr, fix in json.loads(overrides.read_text(encoding="utf-8")).items():
            if fr in cache:
                cache[fr] = {**cache[fr], **{k: v for k, v in fix.items() if ok(fr, v)}}
    OUT.mkdir(parents=True, exist_ok=True)
    for lang in ("en", "ar"):
        table = {fr: cache[fr][lang] for fr in strings if fr in cache}
        (OUT / f"{lang}.json").write_text(json.dumps(table, ensure_ascii=False, indent=0), encoding="utf-8")
    missing = [s for s in strings if s not in cache]
    print(f"fin : {len(strings) - len(missing)}/{len(strings)} traduites ; restées en français : {len(missing)}")
    for s in missing[:20]:
        print("  -", s[:100])


def _safe(fn, batch):
    try:
        return fn(batch)
    except Exception as problem:                        # noqa: BLE001 - one batch failing does not stop the rest
        print("  lot en échec :", type(problem).__name__, str(problem)[:120], flush=True)
        return {}


if __name__ == "__main__":
    main()
