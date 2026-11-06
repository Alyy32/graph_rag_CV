"""Pre-fill the O*NET -> ESCO crosswalk from a manual review of all 135 categories.

Each decision is one of:
    n           take candidate n (1-5) from the model's proposal
    "SKIP"      no ESCO skill fits; the category stays unlinked
    ("=", lbl)  use the ESCO skill with this exact preferred label, even though
                the model did not propose it

Writes data/external/onet/category_to_esco.csv with a `review` column so the
weak choices can be found again: ok (>=0.65), check (0.55-0.65), weak (<0.55).
"""
import csv
import sys
from pathlib import Path

ROOT = Path(r"C:\Users\MSI\Desktop\PFE_Polytech")
sys.path.insert(0, str(ROOT))

PROPOSED = ROOT / "data/external/onet/category_to_esco_proposed.csv"
OUT = ROOT / "data/external/onet/category_to_esco.csv"

DECISIONS = {
    "Analytical or scientific software": 2,
    "Data base user interface and query software": 1,
    "Medical software": 1,
    "Financial analysis software": 1,
    "Computer aided design CAD software": 1,
    "Enterprise resource planning ERP software": 1,
    "Human resources software": "SKIP",
    "Graphics or photo imaging software": 2,
    "Project management software": 1,
    "Document management software": 1,
    "Development environment software": 1,
    "Materials requirements planning logistics and supply chain software": "SKIP",
    "Industrial control software": 1,
    "Accounting software": 1,
    "Customer relationship management CRM software": 1,
    "Computer based training software": "SKIP",
    "Compliance software": "SKIP",
    "Computer aided manufacturing CAM software": 1,
    "Information retrieval or search software": 3,
    "Map creation software": 1,
    "Point of sale POS software": "SKIP",
    "Music or sound editing software": 1,
    "Word processing software": 1,
    "Calendar and scheduling software": "SKIP",   # "operate calender machine" is textiles
    "Inventory management software": 3,
    "Data base management system software": 1,
    "Network monitoring software": 1,
    "Program testing software": 1,
    "Web platform development software": 1,
    "Video creation and editing software": 1,
    "Time accounting software": "SKIP",
    "Object or component oriented development software": 2,
    "Web page creation and editing software": 2,
    "Facilities management software": 2,
    "Operating system software": 1,
    "Expert system software": "SKIP",
    "Data base reporting software": 1,
    "Transaction security and virus protection software": 1,
    "Presentation software": 1,
    "Desktop publishing software": 1,
    "Geographic information system": 1,
    "Library software": "SKIP",                   # "use software libraries" is code libraries
    "Tax preparation software": 1,
    "Business intelligence and data analysis software": 1,
    "Enterprise application integration software": 1,
    "Data mining software": 1,
    "Metadata management software": 1,
    "Configuration management software": 1,
    "Optical character reader OCR or scanning software": 1,
    "Network security or virtual private network VPN management software": 1,
    "Backup or archival software": 2,
    "Administration software": 1,
    # Docker, Kubernetes and Spring Boot live here; no ESCO concept covers
    # containerisation, so this is the closest and it is deliberately flagged
    "Application server software": 1,
    "Mobile location based services software": 2,
    "Compiler and decompiler software": "SKIP",
    "Access software": 1,
    "Desktop communications software": 2,
    "Electronic mail software": 1,
    "Route navigation software": 1,
    "Categorization or classification software": 1,
    "Foreign language software": 2,
    "Spreadsheet software": 1,
    "Voice recognition software": 2,
    "Office suite software": 1,
    "Procurement software": 1,
    "Video conferencing software": 1,
    "Network security and virtual private network VPN equipment software": 1,
    "Content workflow software": 1,
    "Filesystem software": "SKIP",
    "Network conferencing software": 1,
    "Device drivers or system software": 1,
    "Graphical user interface development software": 3,
    "Helpdesk or call center software": 2,
    "Internet browser software": "SKIP",
    "Requirements analysis and system architecture software": 1,
    "Cloud-based data access and sharing software": 1,
    "Label making software": "SKIP",
    "Pattern design software": "SKIP",            # sewing patterns vs software patterns
    "Switch or router software": 3,
    "Internet protocol IP multimedia subsystem software": 3,
    "Process mapping and design software": 3,
    "Sales and marketing software": "SKIP",
    "Charting software": 1,
    "Cloud-based management software": 3,
    "Data conversion software": 1,
    "Internet directory services software": 1,
    "Network operating system enhancement software": 1,
    "Risk management data and analysis software": 2,
    "Transaction server software": "SKIP",
    "Flight control software": 1,
    "Instant messaging software": 1,
    "Object oriented data base management software": 1,
    "Clustering software": "SKIP",
    # Git lives here; the right ESCO concept exists but was not proposed
    "File versioning software": ("=", "tools for software configuration management"),
    "Authentication server software": 1,
    "Enterprise system management software": "SKIP",
    "Multi-media educational software": 1,
    "Platform interconnectivity software": 1,
    "Storage networking software": 1,
    "Communications server software": 3,
    "Action games": 1,
    "Mobile operator specific application software": 1,
    "Network connectivity terminal emulation software": 1,
    "Spell checkers": 3,
    "Aviation ground support software": 1,
    "Cloud-based protection or security software": 2,
    "Contact center software": 2,
    "Data compression software": "SKIP",
    "Dictionary software": 1,
    "Interactive voice response software": "SKIP",
    "Legal management software": 1,
    "License management software": "SKIP",
    "Network operation system software": 1,
    "Portal server software": "SKIP",
    "Procedure management software": 2,
    "WAN switching software and firmware": 1,
    "Bar coding software": 1,
    "Computer aided design CAD and computer aided manufacturing CAM system": 1,
    "Gateway software": "SKIP",
    "Mailing and shipping software": 1,
    "Mobile messaging service software": 1,
    "Storage media loading software": 1,
    "Audit software": 2,
    "Bridge software": "SKIP",                    # bridge engineering is civil engineering
    "Computer imaging software": 3,
    "Fax software": "SKIP",
    "Graphics card driver software": ("=", "develop ICT device driver"),
    "LAN software": 1,
    "Manufacturing execution system MES software": 1,
    "Optical network management software": 1,
    "Printer driver software": 1,
    "Software defined networking/ virtualization software": 1,
    "Text to speech conversion software": "SKIP",
    "Voice synthesizer and recognition software": 3,
    "Wireless software": "SKIP",
}


def main() -> int:
    from src.cv_pipeline.skills import SkillExtractor

    extractor = SkillExtractor()
    by_label = {}
    for uri, info in extractor.info.items():
        by_label.setdefault(info["label"], uri)

    rows = list(csv.DictReader(PROPOSED.open(encoding="utf-8-sig")))
    known = {r["category"] for r in rows}
    missing = known - set(DECISIONS)
    extra = set(DECISIONS) - known
    if missing:
        print(f"NO DECISION for {len(missing)}: {sorted(missing)[:6]}")
    if extra:
        print(f"UNKNOWN category names in DECISIONS: {sorted(extra)[:6]}")

    out, counts = [], {"ok": 0, "check": 0, "weak": 0, "skip": 0, "manual": 0}
    for row in rows:
        decision = DECISIONS.get(row["category"], "SKIP")
        uri, label, score, review = "SKIP", "", "", "skip"

        if isinstance(decision, tuple):
            label = decision[1]
            uri = by_label.get(label, "")
            if not uri:
                print(f"  label not found in ESCO: {label!r}")
                uri, review = "SKIP", "skip"
            else:
                review, score = "manual", ""
        elif decision != "SKIP":
            uri = row[f"uri_{decision}"]
            label = row[f"candidate_{decision}"]
            score = float(row[f"score_{decision}"])
            review = "ok" if score >= 0.65 else ("check" if score >= 0.55 else "weak")
            score = f"{score:.4f}"

        counts[review] += 1
        out.append({
            "unspsc_code": row["unspsc_code"], "category": row["category"],
            "n_technologies": row["n_technologies"], "n_hot": row["n_hot"],
            "chosen_esco_uri": uri, "chosen_esco_label": label,
            "score": score, "review": review,
            "sample_technologies": row["sample_technologies"],
        })

    with OUT.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(out[0]))
        writer.writeheader()
        writer.writerows(out)

    linked = sum(int(r["n_technologies"]) for r in out if r["chosen_esco_uri"] != "SKIP")
    total = sum(int(r["n_technologies"]) for r in out)
    print(f"written: {OUT}")
    print(f"  {counts}")
    print(f"  {len(out) - counts['skip']}/{len(out)} categories linked, "
          f"covering {linked}/{total} technology entries ({linked / total:.0%})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
