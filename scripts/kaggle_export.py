"""Export the exact questions the local model gets, to ask a larger model elsewhere.

The benchmarks need Neo4j, the fine-tuned encoders and the company sites, none of
which can go to Kaggle. What the LLM is asked, though, is plain text: this builds
those questions once, on this PC, with the project's own code, and writes them to
kaggle_llm/prompts.json. The Kaggle notebook then answers each one with several
models under identical settings; scripts/kaggle_score.py scores the answers here.

Three kinds of question, the three places the platform uses the LLM:

    deduction   one yes/no per (CV sentence, missing skill) pair the graph and
                the retriever propose  -> how much of the job the CV is credited with
    letter      one application letter per company, from numbered sources
                -> invented names/numbers, gender agreement, length
    judge       one yes/no per sentence of a letter, "is this claim in the CV?"
                -> the check that failed on the 9B (10 false alarms in 12, or
                   0 of 3 inventions caught)

Needs Neo4j started. Only the project's synthetic sample CVs are used: no real
student's text ever goes into the file.

    python scripts/kaggle_export.py
"""
from __future__ import annotations

import importlib.util
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.getLogger("neo4j").setLevel(logging.ERROR)

OUT = ROOT / "kaggle_llm" / "prompts.json"
V1_LETTERS = ROOT / "report" / "metrics" / "letters_v1.json"
OPTIONS = {"temperature": 0, "seed": 0, "num_ctx": 4096, "num_predict": 4096}

# The three claims about the student that were invented in the 9B's first letters,
# found by reading them one by one; every other sentence was read and found sound.
INVENTED = ("apprentissage supervisé et non supervisé", "tableaux de bord intuitifs",
            "précédents stages")


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    from src.cv_pipeline import letter as L
    from src.cv_pipeline.companies import Fetcher, display_name
    from src.cv_pipeline.graph import EscoGraph
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.reasoner import PAIR_SCHEMA, PAIR_SYSTEM, Reasoner
    from src.cv_pipeline.skills import SkillExtractor

    graph = EscoGraph()
    if graph.backend != "neo4j":
        print("Neo4j is not reachable: start it in Neo4j Desktop first. The missing skills "
              "depend on the graph, and exporting from the backup copy would ask different questions.")
        return 1
    bench, letters = load("bench_deduction"), load("bench_letters")
    matcher = OccupationMatcher(use_reranker=False)
    extractor = SkillExtractor(encoder=matcher.retriever, reasoner=None)

    prompts, meta = [], {"deduction": {}, "letters": {}}

    # ---------------------------------------------------------------- deduction
    for name, (cv, target) in bench.CVS.items():
        found = extractor.extract(cv)
        uri = matcher.match([target], top_n=1)[0].matches[0].uri
        gap = extractor.gap_against(graph, uri, found, reason=False)
        pairs = extractor.deduction_pairs(gap["missing"], found.sentences)
        meta["deduction"][name] = {"target": target, "required": gap["required"],
                                   "base_covered": len(gap["covered"]) + len(gap["plausible"]),
                                   "pairs": len(pairs)}
        for requirement, sentence in pairs:
            prompts.append({"id": f"deduction/{name}/{len(prompts)}", "kind": "deduction", "cv": name,
                            "uri": requirement["uri"], "label": requirement["label"], "sentence": sentence,
                            "system": PAIR_SYSTEM, "format": PAIR_SCHEMA,
                            "user": f"Phrase : {sentence}\nCompétence : {requirement['label']}"})
        print(f"deduction  {name:26} {len(pairs):3d} questions  ({gap['required']} skills required)")

    # ------------------------------------------------------------------ letters
    class Recorder(Reasoner):
        """Takes the question and answers nothing: write_letter builds the real prompt."""

        def __init__(self):
            super().__init__()
            self.asked = []

        def generate(self, system, user):
            self.asked.append({"system": system, "user": user, "format": self._format})
            return '{"faits_entreprise": [], "lignes_cv": [1], "lettre": "x"}'

    rows = graph._run("""
        MATCH (c:Company)-[:CODED_AS]->(n:NAF)<-[:INCLUDES]-(s:Sector)
        RETURN DISTINCT c {.siren,.name,.city,.website,.email,.address,.headcount,.departement} AS company,
               s.code AS sector, s.label_fr AS sector_label, n.code AS naf
        ORDER BY company.siren""")
    by_siren = {}
    for row in rows:
        by_siren.setdefault(row["company"]["siren"], row)
    it = [r for r in by_siren.values() if r["naf"].startswith("62")][:8]
    food = [r for r in by_siren.values() if r["naf"].startswith("56")][:3]
    cases = ([(bench.CVS["étudiante ILIA (data)"][0], "data scientist", r, ["statistics", "machine learning"]) for r in it]
             + [(letters.COOK_CV, "commis de cuisine", r, ["food hygiene"]) for r in food])
    fetcher, recorder = Fetcher(), Recorder()
    for cv, job, row, skills in cases:
        company = row["company"]
        path = {"sector": row["sector"], "sector_label": row["sector_label"], "naf": row["naf"]}
        pages = L.read_company_site(company.get("website", ""), fetcher)
        recorder.asked.clear()
        L.write_letter(recorder, company, path, job, cv, pages=pages, skills=skills, judge=False)
        if not recorder.asked:
            continue
        facts, lines, name = L.site_facts(pages), L.cv_lines(cv), display_name(company["name"])
        asked = recorder.asked[0]
        key = f"letter/{company['siren']}"
        meta["letters"][key] = {
            "company": name, "job": job, "feminine": L.writes_in_feminine(cv),
            "n_facts": len(facts), "n_lines": len(lines),
            "sources": facts + lines + [name, company["name"], company.get("city", ""), job,
                                        row["sector_label"] or "", *skills]}
        prompts.append({"id": key, "kind": "letter", **asked})
        print(f"letter     {name:26} {len(facts)} facts from the site, {len(lines)} CV lines")
    fetcher.clear()

    # -------------------------------------------------------------------- judge
    if V1_LETTERS.exists():
        v1 = json.loads(V1_LETTERS.read_text(encoding="utf-8"))["letters_detail"]
        for letter in v1:
            cook = letter["target_job"] == "commis de cuisine"
            cv = letters.COOK_CV if cook else bench.CVS["étudiante ILIA (data)"][0]
            skills = ["food hygiene"] if cook else ["statistics", "machine learning"]
            lines = L.cv_lines(cv)
            cv_block = "\n".join(f"- {x}" for x in lines
                                 + [f"(compétence reconnue par le graphe) {s}" for s in skills])
            for sentence in L.student_sentences(letter["text"]):
                prompts.append({
                    "id": f"judge/{len(prompts)}", "kind": "judge", "company": letter["company"],
                    "sentence": sentence, "invented": any(x in sentence for x in INVENTED),
                    "system": L.JUDGE_SYSTEM, "format": L.JUDGE_SCHEMA,
                    "user": f"LIGNES DU CV :\n{cv_block}\n\nPHRASE : {sentence}"})
        judged = [p for p in prompts if p["kind"] == "judge"]
        print(f"judge      {len(judged)} sentences, {sum(p['invented'] for p in judged)} of them invented")
    else:
        print("judge      skipped: report/metrics/letters_v1.json is missing")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"options": OPTIONS, "meta": meta, "prompts": prompts},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    kinds = {k: sum(p["kind"] == k for p in prompts) for k in ("deduction", "letter", "judge")}
    print(f"\n{len(prompts)} questions {kinds} -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
