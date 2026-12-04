"""Score every model's answers on the same questions, and print the comparison.

Reads kaggle_llm/prompts.json (the questions) and every answers_*.json in
kaggle_llm/results/ (downloaded from Kaggle, or made by run_prompts_local.py),
with capacity.json for what fits and how fast.

What is scored automatically, and what is not:

  deduction  coverage the CV is credited with (the number the platform shows),
             malformed replies, agreement with the reference model's yes/no
  letter     reply is valid, cites only sources that exist, names/numbers/emails
             with no source, wrong gender agreement for a feminine CV, length
  judge      of the invented sentences, how many are caught; of the sound ones,
             how many are wrongly flagged

NOT scored: a claim in ordinary words that no source supports (« j'ai encadré une
équipe »). No program can see that; the letters are written to letters_<model>.md
and must be read by a person. The table says so.

    python scripts/kaggle_score.py                  # the 9B on this PC is the reference
    python scripts/kaggle_score.py --reference answers_qwen3_5_9b.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BASE = ROOT / "kaggle_llm"
OUT = ROOT / "report" / "metrics"
MASCULINE = re.compile(r"(?i)\b(convaincu|honoré|ravi|motivé|prêt|opérationnel|passionné|familier)\b")


def read_json(text: str):
    block = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(block.group(0)) if block else None
    except ValueError:
        return None


def score_deduction(prompts, meta, answers):
    """Per CV, the coverage the platform would show, and how often the reply was unusable."""
    per_cv, malformed, asked = {}, 0, 0
    held: dict = {}
    accepted_pairs = {}
    for p in prompts:
        if p["kind"] != "deduction":
            continue
        asked += 1
        reply = read_json(answers.get(p["id"], {}).get("content", ""))
        verdict = reply.get("demontre") if isinstance(reply, dict) else None
        if not isinstance(verdict, bool):
            malformed += 1
            verdict = False
        accepted_pairs[p["id"]] = verdict
        # the platform keeps one deduction per requirement: the first pair judged true
        if verdict:
            held.setdefault(p["cv"], set()).add(p["uri"])
    for cv, m in meta["deduction"].items():
        per_cv[cv] = round((m["base_covered"] + len(held.get(cv, set()))) / max(1, m["required"]), 3)
    return {"coverage": per_cv, "mean_coverage": round(sum(per_cv.values()) / max(1, len(per_cv)), 3),
            "deduced": sum(len(v) for v in held.values()), "questions": asked, "malformed": malformed,
            "verdicts": accepted_pairs}


def score_letters(prompts, meta, answers, name):
    from src.cv_pipeline.letter import MAX_WORDS, unsupported_terms
    rows, report = [], []
    for p in prompts:
        if p["kind"] != "letter":
            continue
        m = meta["letters"][p["id"]]
        reply = read_json(answers.get(p["id"], {}).get("content", ""))
        ok = isinstance(reply, dict) and isinstance(reply.get("lettre"), str)
        text = reply["lettre"].strip() if ok else ""
        facts = reply.get("faits_entreprise", []) if ok else []
        lines = reply.get("lignes_cv", []) if ok else []
        valid = ok and all(isinstance(i, int) and 1 <= i <= m["n_facts"] for i in facts) \
            and all(isinstance(i, int) and 1 <= i <= m["n_lines"] for i in lines)
        words = len(text.split())
        unsupported = unsupported_terms(text, m["sources"]) if text else []
        wrong_gender = m["feminine"] and bool(MASCULINE.search(text))
        rows.append({"company": m["company"], "ok": bool(text) and valid, "words": words,
                     "too_long": words > MAX_WORDS + 40, "too_short": 0 < words < 40,
                     "unsupported": unsupported, "wrong_gender": wrong_gender,
                     "feminine_cv": m["feminine"]})
        report.append(f"## {m['company']} — {m['job']}\nnon sourcé : {unsupported} | genre : "
                      f"{'FAUX' if wrong_gender else 'ok'} | {words} mots\n\n{text}\n")
    n = max(1, len(rows))
    summary = {"letters": len(rows), "valid": sum(r["ok"] for r in rows),
               "with_unsupported_terms": sum(bool(r["unsupported"]) for r in rows),
               "unsupported_terms": sum(len(r["unsupported"]) for r in rows),
               "wrong_gender": sum(r["wrong_gender"] for r in rows),
               "feminine_letters": sum(r["feminine_cv"] for r in rows),
               "median_words": sorted(r["words"] for r in rows)[len(rows) // 2] if rows else 0,
               "too_short_or_long": sum(r["too_long"] or r["too_short"] for r in rows)}
    safe = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    (BASE / "results" / f"letters_{safe}.md").write_text(f"# Lettres de {name}\n\n" + "\n".join(report), encoding="utf-8")
    return summary


def score_judge(prompts, answers):
    invented = sound = caught = false_alarms = malformed = 0
    for p in prompts:
        if p["kind"] != "judge":
            continue
        reply = read_json(answers.get(p["id"], {}).get("content", ""))
        if not isinstance(reply, dict):
            malformed += 1
        # the rule the platform applies (letter.judge_claims): flagged unless motivation, or justified
        flagged = (not isinstance(reply, dict)) or (reply.get("nature") != "motivation" and reply.get("justifiee") is not True)
        if p["invented"]:
            invented += 1
            caught += flagged
        else:
            sound += 1
            false_alarms += flagged
    return {"invented": invented, "caught": caught, "sound": sound, "false_alarms": false_alarms, "malformed": malformed}


def agreement(a: dict, b: dict) -> float | None:
    keys = [k for k in a if k in b]
    return round(sum(a[k] == b[k] for k in keys) / len(keys), 3) if keys else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", default="answers_qwen3_5_9b_pc.json")
    args = parser.parse_args()

    data = json.loads((BASE / "prompts.json").read_text(encoding="utf-8"))
    prompts, meta = data["prompts"], data["meta"]
    results_dir = BASE / "results"
    capacity = {}
    cap_file = results_dir / "capacity.json"
    if cap_file.exists():
        capacity = {c["tag"]: c for c in json.loads(cap_file.read_text(encoding="utf-8")) if c.get("tag")}

    scored = {}
    for path in sorted(results_dir.glob("answers_*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        answers = {a["id"]: a for a in raw["answers"]}
        seconds = [a["seconds"] for a in raw["answers"]]
        scored[path.name] = {
            "model": raw["name"], "tag": raw["model"].replace(" (PC)", ""),
            "deduction": score_deduction(prompts, meta, answers),
            "letters": score_letters(prompts, meta, answers, raw["name"]),
            "judge": score_judge(prompts, answers),
            "median_seconds": sorted(seconds)[len(seconds) // 2] if seconds else None}
    if not scored:
        print(f"No answers in {results_dir}: run scripts/run_prompts_local.py, or download the Kaggle results there.")
        return 1
    reference = scored.get(args.reference) or next(iter(scored.values()))
    for entry in scored.values():
        entry["deduction"]["agrees_with_reference"] = agreement(entry["deduction"]["verdicts"], reference["deduction"]["verdicts"])
        del entry["deduction"]["verdicts"]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "model_comparison.json").write_text(json.dumps({"reference": reference["model"], "capacity": capacity,
                                                          "models": scored}, ensure_ascii=False, indent=1), encoding="utf-8")

    head = ["modèle", "tient sur GPU", "jetons/s", "couverture (déduction)", "réponses mal formées",
            "lettres : termes sans source", "genre faux", "juge : inventions vues", "juge : fausses alertes", "s/réponse"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for entry in scored.values():
        c = capacity.get(entry["tag"], {})
        d, l, j = entry["deduction"], entry["letters"], entry["judge"]
        fits = f"{c['on_gpu_pct']} %" if c.get("on_gpu_pct") is not None else "(PC)"
        lines.append("| " + " | ".join(map(str, [
            entry["model"], fits, c.get("tokens_per_s", "—"), f"{d['mean_coverage']:.1%}",
            f"{d['malformed']}/{d['questions']}", f"{l['unsupported_terms']} dans {l['with_unsupported_terms']}/{l['letters']}",
            f"{l['wrong_gender']}/{l['feminine_letters']}", f"{j['caught']}/{j['invented']}",
            f"{j['false_alarms']}/{j['sound']}", entry["median_seconds"]])) + " |")
    table = "\n".join(lines)
    note = ("\n\nNon mesuré automatiquement : une affirmation en mots ordinaires qu'aucune source ne soutient. "
            "Lire les lettres (kaggle_llm/results/letters_*.md).")
    (OUT / "model_comparison.md").write_text(table + note + "\n", encoding="utf-8")
    print(table + note)
    print(f"\nreference: {reference['model']}  ->  {OUT.relative_to(ROOT) / 'model_comparison.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
