"""Does a target job typed the way students type it reach the right occupation?

Students write « stage data scientist », « stagiaire comptable », « alternance
développeur ». The models were trained on job titles, which never carry those
words -- and « stage » is also English for a theatre stage: « stage PFE »
resolved to `technicien plateau`, and the company search then went to
theatres and concert promoters.

Each query below is labelled with the ESCO occupations that count as right
(labels written for this bench from ESCO's own titles; one person). The
figure is top-1 accuracy, plus how many queries land in the performing arts.

    python scripts/bench_student_queries.py            # current matcher
    python scripts/bench_student_queries.py --raw      # without the cleaning, for comparison
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.getLogger("neo4j").setLevel(logging.ERROR)

DEV = {"software developer", "web developer"}
CASES = [
    ("stage data scientist", {"data scientist"}),
    ("stage PFE data scientist", {"data scientist"}),
    ("stagiaire data analyst", {"data analyst"}),
    ("stage développeur web", {"web developer"}),
    ("stage développeur full stack", DEV),
    ("stage de fin d'études développeur", DEV),
    ("alternance développeur", DEV),
    ("Développeuse data stagiaire", {"data scientist", "data analyst", "data engineer"}),
    ("stage ingénieur IA", {"artificial intelligence engineer"}),
    ("stage PFE intelligence artificielle", {"artificial intelligence engineer"}),
    ("stagiaire comptable", {"bookkeeper", "accountant", "accounting assistant"}),
    ("stage en comptabilité", {"bookkeeper", "accountant", "accounting assistant"}),
    ("alternance commercial", {"commercial sales representative", "sales representative"}),
    ("stage cuisinier", {"cook"}),
    ("apprenti cuisinier", {"cook", "kitchen assistant"}),
    ("stage infirmier", {"nurse responsible for general care"}),
    ("stage marketing digital", {"online marketer", "digital marketing manager", "marketing assistant"}),
    ("stage ressources humaines", {"human resources assistant", "human resources officer"}),
    ("stage chef de projet", {"project manager", "ICT project manager"}),
    ("stage UX designer", {"user interface designer"}),
    ("stage DevOps", {"cloud DevOps engineer"}),
    ("stage administrateur système", {"ICT system administrator"}),
    ("stage développeur mobile", {"mobile application developer"}),
    ("stagiaire architecte", {"architect"}),
    ("apprenti électricien", {"electrician", "building electrician", "domestic electrician"}),
    ("stage boulangerie", {"baker"}),
    ("stage réceptionniste hôtel", {"hospitality establishment receptionist", "receptionist"}),
    ("stage journalisme", {"journalist"}),
    ("stage graphiste", {"graphic designer"}),
    ("stage ingénieur mécanique", {"mechanical engineer"}),
    ("stage génie civil", {"civil engineer", "civil engineering technician"}),
    ("stage kinésithérapeute", {"physiotherapist"}),
    ("stage cybersécurité", {"ICT security administrator", "ICT security technician",
                             "cyber incident responder", "cybersecurity risk manager"}),
    ("stage PFE", None),     # no job in it: must not resolve to a confident occupation
    ("stage", None),
    # controls without internship words: must not get worse
    ("data scientist", {"data scientist"}),
    ("développeur web", {"web developer"}),
    ("cuisinier", {"cook"}),
    ("stage manager", {"stage manager"}),
]
PERFORMING_ARTS = ("stage", "theatre", "theater", "lighting", "scenery", "props", "rigger",
                   "costume", "performance", "circus", "choreographer", "actor", "musician",
                   "singer", "dancer", "sound operator", "video operator", "pyrotechnician")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", action="store_true", help="match without removing internship words")
    args = parser.parse_args()
    from src.cv_pipeline import match as match_module
    if args.raw:
        match_module.clean_title = lambda title: title
    matcher = match_module.OccupationMatcher(use_reranker=True)
    right = scored = arts = 0
    rows = []
    for query, accepted in CASES:
        top = matcher.match([query], top_n=1)[0]
        title, confidence = top.matches[0].title, top.matches[0].confidence
        in_arts = any(word in title.lower() for word in PERFORMING_ARTS) and title != "stage manager"
        arts += in_arts and accepted is not None and "stage manager" not in accepted
        ok = None
        if accepted is not None:
            scored += 1
            ok = title in accepted
            right += ok
        rows.append({"query": query, "top1": title, "confidence": confidence, "ok": ok})
        flag = "  " if ok is None else ("ok" if ok else "XX")
        print(f"{flag} {query:38} -> {title} ({confidence:.0%})")
    summary = {"mode": "raw" if args.raw else "cleaned", "top1_accuracy": round(right / scored, 3),
               "right": right, "scored": scored, "landed_in_performing_arts": arts, "rows": rows}
    out = ROOT / "report" / "metrics" / f"student_queries_{summary['mode']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{summary['mode']}: top-1 {right}/{scored} = {right / scored:.1%}, "
          f"{arts} landed in the performing arts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
