"""How well CV sentences are linked to ESCO skills, field by field.

The extractor was tuned on ESCO's own wording, mostly English. A platform for all
students must also read a care assistant's or an accountant's CV, in French. This
measures it, at the three stages of the activity tier, so a weak score says where:

  retrieval  the right skill is among the retriever's 20 candidates
  choice     the cross-encoder ranks it first among them (thresholds ignored)
  kept       the extractor actually returns it (thresholds applied, every tier)

The sentences are written for this test in CV style (French, short, factual) and
are NOT taken from ESCO, which trained the linker: 5 per field, each with the
ESCO skill(s) a reader would accept. All made up.

    python -m scripts.eval_skills_by_field              # the models of models/
    python -m scripts.eval_skills_by_field --json out.json
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# field -> [(sentence, [acceptable ESCO labels, French or English])]
CASES = {
    "soins": [
        ("Surveillance des constantes (tension, température) et transmission à l'équipe infirmière.",
         ["surveiller les signes vitaux des patients", "prendre la tension artérielle et l’analyser"]),
        ("Aide aux transferts lit-fauteuil des résidents à mobilité réduite.", ["transférer des patients"]),
        ("Mesure de la tension artérielle des résidents chaque matin.",
         ["prendre la tension artérielle et l’analyser", "surveiller les signes vitaux des patients"]),
        ("Respect strict des protocoles d'hygiène et des précautions standard dans le service.",
         ["mettre en application des normes d’hygiène", "respecter les normes d’hygiène personnelle"]),
        ("Archivage et mise à jour des dossiers des patients du service.",
         ["archiver les dossiers de patients", "trouver les dossiers médicaux des patients"]),
    ],
    "mécanique": [
        ("Vidanges et graissage des moteurs des véhicules clients.", ["lubrifier des moteurs"]),
        ("Remplacement des plaquettes et entretien des systèmes de freinage.", ["entretenir des systèmes de freinage"]),
        ("Équilibrage des pneus après montage sur les jantes.", ["équilibrer des pneus"]),
        ("Diagnostic des pannes électroniques avec une valise de diagnostic.",
         ["utiliser des outils de diagnostic dans les réparations électroniques",
          "effectuer des procédures de diagnostic de véhicules", "diagnostiquer des problèmes avec les véhicules"]),
        ("Entretien courant des véhicules des clients selon le carnet du constructeur.",
         ["effectuer l’entretien d’un véhicule", "maintenir l’entretien d’un véhicule"]),
    ],
    "commerce": [
        ("Tenue de la caisse et encaissement des achats des clients.", ["gérer les opérations de caisse"]),
        ("Mise en rayon et réassort des produits dans le magasin.", ["remplir des rayons"]),
        ("Conseil personnalisé aux clientes sur les nouvelles collections.", ["conseiller les clients"]),
        ("Accueil des clients à leur arrivée dans le magasin.", ["accueillir les clients"]),
        ("Pose des étiquettes de prix sur les nouveaux produits.", ["apposer des étiquettes de prix"]),
    ],
    "comptabilité": [
        ("Saisie des écritures comptables des clients du cabinet.", ["écritures comptables"]),
        ("Établissement des factures de vente et suivi des règlements.",
         ["établir des factures", "émettre des factures de vente"]),
        ("Participation à l'établissement des bilans annuels des clients.",
         ["réaliser des opérations d’établissement de bilan", "états financiers"]),
        ("Préparation des déclarations de TVA pour les petites entreprises.",
         ["législation relative à la taxe sur la valeur ajoutée"]),
        ("Lecture et analyse des états financiers des entreprises clientes.",
         ["interpréter des états financiers", "états financiers"]),
    ],
    "biologie": [
        ("Observation de coupes de tissus végétaux au microscope.",
         ["utiliser un microscope", "examiner des spécimens de cellules au microscope", "techniques microscopiques"]),
        ("Analyse de cultures cellulaires au laboratoire.", ["analyser des cultures de cellules"]),
        ("Expériences de biologie moléculaire sur des plants de blé.", ["biologie moléculaire"]),
        ("Mesure de la qualité de l'eau d'une rivière, pH et nitrates.",
         ["gérer des analyses de qualité de l’eau", "mesurer des paramètres de qualité de l’eau",
          "interpréter des données scientifiques pour évaluer la qualité de l’eau"]),
        ("Utilisation des techniques et du matériel de laboratoire au quotidien.",
         ["techniques de laboratoire", "utiliser du matériel de laboratoire", "matériel de laboratoire"]),
    ],
    "informatique": [
        ("Développement de tests logiciels automatisés pour l'API de l'application.",
         ["développer des tests logiciels automatisés"]),
        ("Conception des schémas de base de données PostgreSQL du projet.", ["créer des schémas de base de données"]),
        ("Déploiement de l'application sur des ressources cloud.", ["déployer des ressources en nuage"]),
        ("Rédaction de la documentation de la base de données de l'équipe.",
         ["écrire la documentation d’une base de données"]),
        ("Mise en place d'outils de gestion de configuration logicielle.",
         ["outils de gestion de configuration logicielle"]),
    ],
}


def gold_uris(extractor, labels):
    """The URIs of the acceptable labels (French or English)."""
    by_label = {}
    for uri, info in extractor.info.items():
        by_label.setdefault(info["label_fr"].lower(), uri)
        by_label.setdefault(info["label"].lower(), uri)
    out = {by_label[label.lower()] for label in labels if label.lower() in by_label}
    missing = [label for label in labels if label.lower() not in by_label]
    if missing:
        raise SystemExit(f"label not in ESCO: {missing}")
    return out


def evaluate(extractor) -> dict:
    import numpy as np
    linker = extractor.linker
    rows, by_field = [], {}
    for field, cases in CASES.items():
        stats = {"n": 0, "retrieval": 0, "choice": 0, "kept": 0}
        for sentence, labels in cases:
            gold = gold_uris(extractor, labels)
            positions = {extractor.index[u] for u in gold}
            scores = extractor.similarity([sentence])[0]
            top = np.argsort(-scores)[:20]
            retrieved = bool(positions & set(top.tolist()))
            chosen = False
            if retrieved and linker is not None and linker.present:
                ranked = linker.rank([sentence], top[None, :], extractor.labels_en)[0]
                chosen = int(top[int(np.argmax(ranked))]) in positions
            elif retrieved:
                chosen = int(top[0]) in positions
            found = extractor.extract(sentence)
            kept = bool(gold & set(found.uris))
            stats["n"] += 1
            stats["retrieval"] += retrieved
            stats["choice"] += chosen
            stats["kept"] += kept
            rows.append({"field": field, "sentence": sentence, "retrieval": retrieved, "choice": chosen,
                         "kept": kept, "found": [s.label_fr or s.label for s in found.skills][:6]})
        by_field[field] = stats
    return {"by_field": by_field, "rows": rows}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", type=Path, help="write the detailed results here")
    args = parser.parse_args(argv)
    from sentence_transformers import SentenceTransformer

    from src.cv_pipeline.skills import SkillExtractor
    extractor = SkillExtractor(encoder=SentenceTransformer(str(ROOT / "models" / "retriever")), reasoner=None)
    result = evaluate(extractor)
    print(f"{'domaine':14} {'récupérée (top 20)':>19} {'choisie 1re':>12} {'gardée':>8}")
    total = {"n": 0, "retrieval": 0, "choice": 0, "kept": 0}
    for field, s in result["by_field"].items():
        print(f"{field:14} {s['retrieval']:>13}/{s['n']}     {s['choice']:>7}/{s['n']}  {s['kept']:>5}/{s['n']}")
        for k in total:
            total[k] += s[k]
    print(f"{'TOTAL':14} {total['retrieval']:>13}/{total['n']}     {total['choice']:>7}/{total['n']}  {total['kept']:>5}/{total['n']}")
    for row in result["rows"]:
        if not row["kept"]:
            print(f"  ✗ [{row['field']}] {row['sentence'][:70]} -> {row['found'][:3]}")
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
