"""A made-up profile PDF laid out like LinkedIn's "Enregistrer au format PDF":
a grey sidebar (contact, top skills, languages) beside the main column, a page
footer. Built at test time with Typst, never stored."""
from __future__ import annotations

SOURCE = r"""
#set page(paper: "a4", margin: 0pt, footer: none)
#set text(font: ("Inter", "Arial"), size: 10pt)
#let side(body) = block(width: 100%, inset: 18pt, body)
#grid(columns: (32%, 68%),
  rect(width: 100%, height: 100%, fill: rgb("#eef0f2"), stroke: none, side[
    #text(size: 13pt, weight: "bold")[Coordonnées]
    #v(4pt) camille.martin\@exemple.fr
    #v(2pt) www.linkedin.com/in/camille-martin-exemple (LinkedIn)
    #v(14pt) #text(size: 13pt, weight: "bold")[Principales compétences]
    #v(4pt) Angular
    #v(2pt) Spring Boot
    #v(2pt) PostgreSQL
    #v(14pt) #text(size: 13pt, weight: "bold")[Languages]
    #v(4pt) Anglais (Professional Working)
    #v(2pt) Français (Native or Bilingual)
  ]),
  block(inset: 24pt)[
    #text(size: 24pt)[Camille Martin]
    #v(4pt) Étudiante ingénieure en développement logiciel
    #v(2pt) Lyon, Auvergne-Rhône-Alpes, France
    #v(14pt) #text(size: 15pt)[Résumé]
    #v(4pt) Étudiante en dernière année, passionnée par le développement web full-stack.
    #v(14pt) #text(size: 15pt)[Expérience]
    #v(6pt) *Entreprise Exemple*
    #v(2pt) Stagiaire développeuse full-stack
    #v(2pt) juin 2026 - août 2026 (3 mois)
    #v(2pt) Lyon, France
    #v(2pt) Développement d'une application de réservation avec Angular et Spring Boot, 12 écrans.
    #v(14pt) #text(size: 15pt)[Formation]
    #v(6pt) *École d'ingénieurs Exemple*
    #v(2pt) Cycle ingénieur, Informatique · (2024 - 2027)
  ])
#place(bottom + center, dy: -14pt, text(size: 8pt, fill: gray)[Page 1 of 1])
"""


def linkedin_pdf() -> bytes:
    import typst
    return typst.compile(SOURCE.encode("utf-8"), format="pdf")
