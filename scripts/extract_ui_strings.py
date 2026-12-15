"""Every French sentence the interface can show, for its translation (frontend/public/i18n/).

    python scripts/extract_ui_strings.py        -> data/i18n/strings_fr.json  (list of unique strings)

Sources: the Angular templates (text between tags, placeholder / aria-label / title / matTooltip / alt),
the string literals of the TypeScript files that read like sentences (labels, hints, messages), and the
messages the API sends back (HTTPException, AuthError, MailError, the progress steps of the jobs).
A {{ value }} or ${value} inside a sentence becomes {} : the translation keeps it where it belongs.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "frontend" / "src" / "app"
OUT = ROOT / "data" / "i18n" / "strings_fr.json"

LETTER = re.compile(r"[A-Za-zÀ-ÿ]")
ATTRS = re.compile(r'''\b(?:placeholder|aria-label|title|matTooltip|alt|label|question|hint|caption)\s*=\s*"([^"]+)"''')
CODEY = re.compile(r"^[\w.\-/#:@$]+$|^\s*[\[{(<]|=>|\(\)|\bfunction\b|^(?:https?:|mailto:|data:|/api|/)|\.(?:ts|html|scss|svg|png|json)$")
JUNK = re.compile(r"(?:rgba?|var|calc|translate\w*|scale|rotate)\(|^(?=[^ ]*[.#>\[:=])[a-z0-9.\-#:, >\[\]=\"]+$|\{\{|\}\}")
INTERP = re.compile(r"\{\{.*?\}\}|\$\{[^}]*\}", re.S)
MARK = "⁣VALUE⁣"                              # a {{ value }} while templates are cut
CUT = "⁤"                                          # where a template is cut into separate texts
# words shown on their own that come from TypeScript arrays (statuses, filters)
SHOWN_ALONE = ["envoyée", "relancée", "entretien", "offre", "refus", "abandonnée", "toutes", "à relancer",
               # the distance groups of the companies' list (src/cv_pipeline/companies.py BANDS), alone and counted
               "dans ton département", "à moins de 100 km", "à moins de 300 km", "ailleurs en France",
               "{} dans ton département", "{} à moins de 100 km", "{} à moins de 300 km", "{} ailleurs en France"]


def clean(text: str) -> str:
    text = INTERP.sub("{}", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def wanted(text: str) -> bool:
    if len(text) < 2 or not LETTER.search(text) or CODEY.search(text) or JUNK.search(text):
        return False
    bare = text.replace("{}", "").strip(" .,:;·—-–()!?«»'\"")
    if not bare or not LETTER.search(bare):
        return False
    if re.fullmatch(r"[a-z]+(?:[-_][a-z]+)*", bare) and " " not in bare:
        return False                                     # identifiers, css classes, icon names
    return True


def from_template(template: str) -> set[str]:
    out = set()
    template = re.sub(r"<!--.*?-->", " ", template, flags=re.S)
    # words written inside expressions: {{ ok ? 'Connexion sécurisée' : 'Pas encore activé' }}, [placeholder]="'…'"
    for expr in re.findall(r"\{\{(.*?)\}\}", template, flags=re.S) + re.findall(r'\[[\w.\-]+\]="([^"]*)"', template):
        for literal in re.findall(r"'((?:[^'\\]|\\.)*)'", expr):
            literal = clean(literal.replace("\\'", "'"))
            if re.fullmatch(r"[A-ZÀ-Ý][a-zà-ÿ]{2,}", literal) or (wanted(literal) and (" " in literal or re.search(r"[À-ÿ]", literal))):
                out.add(literal)
    # before cutting lines ({{ }} can span several), and without braces: the cut below splits on "}"
    template = INTERP.sub(MARK, template)
    for value in ATTRS.findall(template):
        out.add(clean(value.replace(MARK, "{}")))
    # icon names (rocket_launch) are not text; @let lines are code
    template = re.sub(r"<mat-icon\b[^>]*>.*?</mat-icon>", CUT, template, flags=re.S)
    template = re.sub(r"(?m)^\s*@let\b.*$", CUT, template)
    # text between tags, cut at Angular control flow (@if (...) {, } @else {, @for ...) -- not at line ends:
    # a sentence wraps over several lines of the template and is one text on screen
    body = re.sub(r"<[^>]*>", CUT, template)
    body = re.sub(r"@(?:if|else if|for|switch|case|defer|empty|else)\b[^{]*\{|\}", CUT, body)
    for piece in body.split(CUT):
        piece = clean(piece.replace(MARK, "{}"))
        # a text node is text: a single word ("Décoller", "Envoyer") is kept too
        if len(piece) >= 2 and LETTER.search(piece) and not JUNK.search(piece) and piece.replace("{}", "").strip(" .,:;·—-–()!?«»'\""):
            out.add(piece)
    return out


def from_typescript(source: str) -> set[str]:
    out = set()
    source = re.sub(r"(?m)^\s*(?:import|export \* from)\b.*$", "", source)
    # 'a ' + 'b' (or `a ${x} ` + 'b') is one sentence on screen
    for _ in range(6):
        joined = re.sub(r"(['`])\s*\+\s*\1", "", source)
        joined = re.sub(r"`\s*\+\s*'((?:[^'\\\n]|\\.)*)'", lambda m: m.group(1) + "`", joined)
        joined = re.sub(r"'((?:[^'\\\n]|\\.)*)'\s*\+\s*`", lambda m: "`" + m.group(1), joined)
        if joined == source:
            break
        source = joined
    templates = re.findall(r"template:\s*`(.*?)`\s*,\s*\n\s*(?:styles|styleUrl|host|changeDetection|\})", source, flags=re.S)
    for t in templates:
        out |= from_template(t)
    source = re.sub(r"(?:template|styles):\s*`.*?`", "", source, flags=re.S)
    # pieces of template kept in constants (AUTH_BACK = `<a …>Découvrir la plateforme</a>`)
    for block in re.findall(r"=\s*`([^`$]*<[a-z][^`$]*)`\s*;", source, flags=re.S):
        out |= from_template(block)
    source = re.sub(r"(?m)^\s*(?://|\*|/\*).*$", "", source)     # comments
    for quote, text in re.findall(r"""(['`])((?:(?!\1)[^\\\n]|\\.)*)\1""", source):
        text = clean(text.replace("\\'", "'").replace("\\n", " "))
        if re.fullmatch(r"[A-ZÀ-Ý][a-zà-ÿ]{2,}", text):     # a label word alone: 'Toutes', 'Relance'
            out.add(text)
        elif wanted(text) and (" " in text or re.search(r"[À-ÿ]", text)) and not re.search(r"[;{}]\s*$|^\.|\bvar\(", text):
            out.add(text)
    return out


def from_metrics() -> set[str]:
    """The jury page's texts come whole from the API (backend/metrics.py): every sentence in it."""
    import ast
    out = set()
    tree = ast.parse((ROOT / "backend" / "metrics.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = clean(node.value)
            if re.fullmatch(r"[A-ZÀ-Ý][a-zà-ÿ]{2,}", text) or (wanted(text) and (" " in text or re.search(r"[À-ÿ]", text))):
                out.add(text)
        elif isinstance(node, ast.JoinedStr):                     # f"... {x} ..." -> "... {} ..."
            parts = [v.value if isinstance(v, ast.Constant) else "{}" for v in node.values]
            text = clean("".join(parts))
            if wanted(text):
                out.add(text)
    return out


def from_backend() -> set[str]:
    out = set()
    pattern = re.compile(r"""(?:HTTPException\(\s*\d+\s*,|AuthError\(|MailError\(|RuntimeError\(|report\(\{"step":)\s*f?(["'])(.+?)\1""")
    for path in list((ROOT / "backend").glob("*.py")) + [ROOT / "backend" / "services.py"]:
        for _, text in pattern.findall(path.read_text(encoding="utf-8")):
            text = clean(re.sub(r"\{[^}]*\}", "{}", text))
            if wanted(text):
                out.add(text)
    return out


def main():
    strings: set[str] = set()
    for path in APP.rglob("*.html"):
        strings |= from_template(path.read_text(encoding="utf-8"))
    for path in APP.rglob("*.ts"):
        if path.name.endswith(".spec.ts"):
            continue
        strings |= from_typescript(path.read_text(encoding="utf-8"))
    strings |= from_backend()
    strings |= from_metrics()
    strings |= set(SHOWN_ALONE)
    index = (ROOT / "frontend" / "src" / "index.html").read_text(encoding="utf-8")
    strings |= {clean(m) for m in re.findall(r'<title>(.*?)</title>', index)}
    ordered = sorted(s for s in strings if LETTER.search(s) and not JUNK.search(s))   # each source filtered already
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(ordered, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(ordered), "chaînes ->", OUT.relative_to(ROOT))


if __name__ == "__main__":
    main()
