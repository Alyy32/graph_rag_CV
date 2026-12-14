"""CV-style sentences for the ESCO skills, to train the skill linker on how students write.

The cross-encoder that picks a sentence's skill was trained on ESCO's definitions
("Surveiller les signes vitaux des patients : contrôler la pression...") and chooses
well only half the time on real CV lines ("Surveillance des constantes et
transmission à l'équipe infirmière") -- in every field, worst in care and retail
(scripts/eval_skills_by_field.py, 2026-12-13: 15/30 chosen first).

This asks the platform's language model, for each skill essential to at least one
job (11,378), two short lines a student could write on a CV to show that skill, in
French, in every field. A line that repeats the skill's label word for word is
dropped (too easy to learn from). The test sentences of eval_skills_by_field.py
are never shown to the model and are kept out of training.

    python -m scripts.make_cv_style_sentences --limit 60        # a trial
    python -m scripts.make_cv_style_sentences                   # all, resumable
    -> data/experiments/cv_style_sentences.jsonl  ({"uri", "label_fr", "line"})
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "experiments" / "cv_style_sentences.jsonl"
BATCH = 30

SYSTEM = """Tu écris des lignes de CV réalistes, en français, comme un étudiant ou un jeune diplômé
les écrirait dans la rubrique Expérience ou Projets, pour montrer une compétence précise.

Pour CHAQUE compétence donnée, écris 2 lignes différentes :
- courtes (6 à 18 mots), concrètes, au style CV : un nom d'action en tête (« Saisie de… »,
  « Mise en place de… », « Accueil de… », « Réalisation de… »), sans « je » ;
- chacune dans un contexte différent (stage, job étudiant, alternance, projet, association) ;
- qui montrent la compétence SANS recopier son intitulé mot pour mot : reformule avec les mots
  du métier, comme dans un vrai CV ;
- sans nom de marque, d'entreprise réelle ni de chiffre inventé précis.

Réponds en JSON : {"items": [{"id": 1, "lines": ["…", "…"]}, …]} avec exactement les id donnés."""
SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
    "id": {"type": "integer"}, "lines": {"type": "array", "items": {"type": "string"}}}, "required": ["id", "lines"]}}},
    "required": ["items"]}


def essential_skills() -> list[dict]:
    csv.field_size_limit(2 ** 31 - 1)
    essential = {r["skillUri"] for r in csv.DictReader(open(ROOT / "data" / "processed" / "occupation_skill_relations.csv",
                                                             encoding="utf-8")) if r["relationType"] == "essential"}
    out = []
    for row in csv.DictReader(open(ROOT / "data" / "processed" / "skills.csv", encoding="utf-8")):
        uri = row["conceptUri"].strip()
        label = (row.get("preferredLabel_fr") or "").strip()
        if uri in essential and label:
            first = (row.get("description_fr") or "").split(". ")[0].strip()
            out.append({"uri": uri, "label_fr": label, "about": first[:220]})
    return out


def held_out() -> set[str]:
    """The evaluation's sentences, never used for training."""
    from scripts.eval_skills_by_field import CASES
    return {sentence for cases in CASES.values() for sentence, _ in cases}


def keep(line: str, label: str) -> bool:
    words = line.split()
    if not 5 <= len(words) <= 25:
        return False
    folded = re.sub(r"\s+", " ", line.lower())
    return label.lower() not in folded                 # the label word for word teaches nothing


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--limit", type=int, default=0, help="only this many skills (a trial)")
    args = parser.parse_args(argv)
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from src.cv_pipeline.reasoner import Reasoner
    from src.cv_pipeline.resume_import import _ask_json

    reasoner = Reasoner()
    if not reasoner.available():
        print("le modèle n'est pas joignable"); return 1
    skills = essential_skills()
    random.Random(7).shuffle(skills)                     # every field early, not alphabetical
    if args.limit:
        skills = skills[:args.limit]
    done = set()
    if OUT.exists():
        done = {json.loads(l)["uri"] for l in OUT.open(encoding="utf-8") if l.strip()}
    todo = [s for s in skills if s["uri"] not in done]
    exam = held_out()
    print(f"{len(skills)} compétences, {len(done)} déjà faites, {len(todo)} à faire", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    written = dropped = 0
    started = time.time()
    with OUT.open("a", encoding="utf-8") as out:
        for start in range(0, len(todo), BATCH):
            batch = todo[start:start + BATCH]
            listing = "\n".join(f"{i}. {s['label_fr']} — {s['about']}" for i, s in enumerate(batch, 1))
            reply = None
            for attempt in range(3):
                try:
                    reply = _ask_json(reasoner, SYSTEM, f"Compétences :\n{listing}", SCHEMA)
                    if reply:
                        break
                except Exception as problem:             # noqa: BLE001 - try again, then skip the batch
                    print("  erreur :", problem, flush=True)
                time.sleep(5 * (attempt + 1))
            for item in (reply or {}).get("items", []):
                i = item.get("id")
                if not isinstance(i, int) or not 1 <= i <= len(batch):
                    continue
                skill = batch[i - 1]
                for line in (item.get("lines") or [])[:3]:
                    line = str(line).strip()
                    if keep(line, skill["label_fr"]) and line not in exam:
                        out.write(json.dumps({"uri": skill["uri"], "label_fr": skill["label_fr"], "line": line},
                                             ensure_ascii=False) + "\n")
                        written += 1
                    else:
                        dropped += 1
            out.flush()
            rate = (start + len(batch)) / max(1, time.time() - started) * 3600
            print(f"  {start + len(batch)}/{len(todo)} compétences | {written} lignes gardées, {dropped} écartées "
                  f"| {rate:,.0f} compétences/h", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
