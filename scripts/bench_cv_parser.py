"""Run the full PDF -> titles -> ESCO chain over a folder of sample CVs.

Usage: python bench_cvs.py <folder-of-pdfs>
Prints, per CV: the detected job titles and the top-1 ESCO occupation for each.
"""
import sys
from pathlib import Path

PROJECT = Path(r"C:\Users\MSI\Desktop\PFE_Polytech")
sys.path.insert(0, str(PROJECT))

import app  # noqa: E402
from src.cv_pipeline.match import OccupationMatcher  # noqa: E402


def main() -> int:
    folder = Path(sys.argv[1])
    pdfs = sorted(folder.glob("*.pdf"))
    if not pdfs:
        print(f"no pdf in {folder}")
        return 1

    matcher = OccupationMatcher()
    totals = {"pdf": 0, "no_text": 0, "no_title": 0, "titles": 0, "unsure": 0}

    for pdf in pdfs:
        totals["pdf"] += 1
        print("=" * 78)
        print(pdf.name)
        try:
            text = app.pdf_text(str(pdf))
        except Exception as error:
            print(f"   PDF UNREADABLE: {type(error).__name__}: {error}")
            totals["no_text"] += 1
            continue
        if not text.strip():
            print("   NO TEXT LAYER (scan)")
            totals["no_text"] += 1
            continue

        titles = app.detect_experiences(text)
        if not titles:
            print(f"   {len(text.splitlines())} lines, NO TITLE DETECTED")
            totals["no_title"] += 1
            continue

        results = matcher.match(titles, top_n=3)
        for title, result in zip(titles, results):
            totals["titles"] += 1
            flag = "  <unsure>" if result.abstain else ""
            top = result.matches[0]
            if result.abstain:
                totals["unsure"] += 1
            runners = ", ".join(m.title for m in result.matches[1:3])
            print(f"   {title[:44]:<44} -> {top.title[:34]:<34} "
                  f"{result.confidence:5.0%}{flag}")
            print(f"   {'':<44}    then: {runners}")

    print("=" * 78)
    print(f"{totals['pdf']} PDFs | unreadable/scan {totals['no_text']} | "
          f"no title found {totals['no_title']} | "
          f"{totals['titles']} titles matched, {totals['unsure']} flagged unsure")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
