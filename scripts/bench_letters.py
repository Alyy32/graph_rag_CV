"""Write real letters for companies in the graph, and count what is unsupported.

For each (CV, company) pair: the company's site is read, qwen3.5:9b writes the
letter, and the check lists every name, acronym, number, email or URL that no
source contains. Writes report/metrics/letters.json (figures) and
report/metrics/letters.md (the letters themselves, to be read by a person --
the automatic check cannot see invented claims in ordinary words).

    python scripts/bench_letters.py
"""
from __future__ import annotations

import importlib.util
import json
import logging
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
logging.getLogger("neo4j").setLevel(logging.ERROR)

from src.cv_pipeline.companies import Fetcher  # noqa: E402
from src.cv_pipeline.graph import EscoGraph  # noqa: E402
from src.cv_pipeline.letter import MAILTO_SAFE_LENGTH, mailto_with, write_letter  # noqa: E402
from src.cv_pipeline.reasoner import Reasoner  # noqa: E402

OUT = ROOT / "report" / "metrics"

# A short cook CV, written for this bench (the deduction bench has none).
COOK_CV = """LUCAS MARTIN
Commis de cuisine
COMPÉTENCES
Cuisine traditionnelle française, pâtisserie, hygiène HACCP
EXPÉRIENCE
Commis de cuisine - Brasserie du Théâtre, Dijon, 2025
Je prépare les entrées et les desserts pour 120 couverts par service
Je respecte les règles d'hygiène et je nettoie le poste après chaque service
Je réceptionne les livraisons et je contrôle les dates de conservation
FORMATION
CAP Cuisine, Lycée hôtelier de Dijon, 2024"""


def main() -> int:
    spec = importlib.util.spec_from_file_location("bd", ROOT / "scripts" / "bench_deduction.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    data_cv = bench.CVS["étudiante ILIA (data)"][0]

    graph = EscoGraph()
    reasoner = Reasoner()
    fetcher = Fetcher()
    rows = graph._run("""
        MATCH (c:Company)-[:CODED_AS]->(n:NAF)<-[:INCLUDES]-(s:Sector)
        RETURN DISTINCT c {.*} AS company, s.code AS sector, s.label_fr AS sector_label, n.code AS naf
        ORDER BY company.siren""")
    by_siren = {}
    for row in rows:
        by_siren.setdefault(row["company"]["siren"], row)
    it = [r for r in by_siren.values() if r["naf"].startswith("62")][:8]
    food = [r for r in by_siren.values() if r["naf"].startswith("56")][:3]
    cases = ([(data_cv, "data scientist", r, ["statistics", "machine learning"]) for r in it]
             + [(COOK_CV, "commis de cuisine", r, ["food hygiene"]) for r in food])

    results, md = [], ["# Lettres générées (qwen3.5:9b, local)\n"]
    for cv, job, row, skills in cases:
        company = row["company"]
        path = {"sector": row["sector"], "sector_label": row["sector_label"], "naf": row["naf"]}
        letter = write_letter(reasoner, company, path, job, cv, fetcher=fetcher, skills=skills)
        link = mailto_with(company.get("email", ""), job, letter.text)
        result = {**letter.as_dict(), "words": len(letter.text.split()),
                  "mailto_length": len(link), "website": company.get("website")}
        results.append(result)
        print(f"{letter.company:30.30} {letter.seconds:5.0f}s  {result['words']:3d} mots  "
              f"faits site {len(letter.site_facts_used)}/{letter.site_facts_offered}  "
              f"lignes CV {len(letter.cv_lines_used)}  non sourcé {letter.unsupported}  "
              f"mailto {len(link)}{'  GÉNÉRIQUE ' + letter.error if letter.generic else ''}")
        md += [f"## {letter.company} — {job}", f"site : {company.get('website')}",
               f"faits du site utilisés : {letter.site_facts_used}",
               f"lignes du CV utilisées : {letter.cv_lines_used}",
               f"non sourcé : {letter.unsupported}", "", letter.text, ""]
    fetcher.clear()

    written = [r for r in results if not r["generic"]]
    summary = {
        "letters": len(results), "written_by_model": len(written),
        "with_unsupported_terms": sum(bool(r["unsupported"]) for r in written),
        "unsupported_terms_total": sum(len(r["unsupported"]) for r in written),
        "with_a_site_fact": sum(bool(r["site_facts_used"]) for r in written),
        "site_unreadable": sum(r["site_facts_offered"] == 0 for r in results),
        "median_seconds": round(statistics.median(r["seconds"] for r in results), 1),
        "median_words": statistics.median(r["words"] for r in written) if written else 0,
        "mailto_over_safe_length": sum(r["mailto_length"] > MAILTO_SAFE_LENGTH for r in results),
        "model": reasoner.model,
        "letters_detail": results,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "letters.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    (OUT / "letters.md").write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "letters_detail"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
