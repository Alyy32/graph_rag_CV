"""Any file a student hands over, turned into text the CV assistant can use.

A CV is built from more than a CV: a certificate photographed with a phone, the
slides of a school project, a report in Word, a spreadsheet of grades. This
reads each of them as text, and only that: what the file says is then a source
like the student's own words, and every line written from it is checked
against it like any other line.

- PDF: its text; a scanned PDF (little or no text) is read page by page as images.
- Word, PowerPoint, LibreOffice (docx, pptx, odt, odp): their XML, no extra package.
- Excel (xlsx): the cell values, sheet by sheet.
- Plain text, Markdown, CSV, JSON: as they are.
- Photos (png, jpg, webp, gif, bmp, tiff): read by the vision model of the API
  that hosts the platform's model (VISION_MODEL), nothing runs on this PC.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree

MAX_BYTES = 10 * 1024 * 1024         # per file
MAX_CHARS = 20_000                   # text kept per file
SCANNED_PAGES = 4                    # pages of a scanned PDF sent to the vision model
VISION_MODEL = os.environ.get("VISION_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")
VISION_PROMPT = ("Transcris fidèlement tout le texte visible de cette image, dans l'ordre de lecture, "
                 "sans résumer ni rien ajouter. S'il n'y a pas de texte, décris en une phrase ce que montre "
                 "l'image (par exemple : un diplôme, une affiche de projet, un tableau de résultats).")

IMAGE = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff"}
PLAIN = {"txt", "md", "csv", "json", "tex", "rtf"}
OFFICE = {"docx", "pptx", "odt", "odp", "ods"}
ACCEPTED = IMAGE | PLAIN | OFFICE | {"pdf", "xlsx"}


class Unreadable(ValueError):
    """The file cannot be read: the message says why, in the student's words."""


def kind_of(name: str, data: bytes) -> str:
    ext = Path(name or "").suffix.lower().lstrip(".")
    if data.startswith(b"%PDF"):
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff":
        return "image"
    if ext in IMAGE:
        return "image"
    if ext in OFFICE or ext == "xlsx":
        return ext
    if ext in PLAIN:
        return "text"
    raise Unreadable(f"Format non pris en charge ({ext or 'inconnu'}) : PDF, photo, Word, PowerPoint, Excel ou texte.")


def read(name: str, data: bytes, vision=None) -> dict:
    """{name, kind, text} for one file. `vision(png_bytes) -> str` reads an image
    (the API's vision model by default)."""
    if not data:
        raise Unreadable(f"{name} est vide.")
    if len(data) > MAX_BYTES:
        raise Unreadable(f"{name} : fichier trop lourd (10 Mo au plus).")
    vision = vision or read_image
    kind = kind_of(name, data)
    if kind == "pdf":
        text = _pdf(data, vision)
    elif kind == "image":
        text = vision(_png(data))
    elif kind in ("docx", "odt", "pptx", "odp", "ods"):
        text = _office(data, kind)
    elif kind == "xlsx":
        text = _xlsx(data)
    else:
        text = _decode(data)
    text = _tidy(text)
    if not text:
        raise Unreadable(f"Rien de lisible dans {name}.")
    return {"name": name, "kind": kind, "text": text[:MAX_CHARS]}


# ----------------------------------------------------------------------- formats
def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return ""


def _pdf(data: bytes, vision) -> str:
    from .cv_parser import pdf_text
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "file.pdf"
        path.write_bytes(data)
        text = pdf_text(path)
    if len(re.sub(r"\s", "", text)) >= 80:
        return text
    # scanned: render the first pages and read them as images
    import fitz
    pages = []
    with fitz.open(stream=data, filetype="pdf") as document:
        for page in list(document)[:SCANNED_PAGES]:
            pages.append(vision(page.get_pixmap(dpi=150).tobytes("png")))
    return "\n\n".join(p for p in pages if p.strip()) or text


def _office(data: bytes, kind: str) -> str:
    """Word and PowerPoint (and their LibreOffice cousins) are zip files of XML:
    the text is in the paragraphs, one per line, slide after slide."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Unreadable("Fichier Office abîmé ou protégé par mot de passe.") from None
    if kind == "docx":
        parts = ["word/document.xml"] + sorted(n for n in archive.namelist()
                                               if re.fullmatch(r"word/(header|footer)\d*\.xml", n))
    elif kind == "pptx":
        slides = [n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        parts = sorted(slides, key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    else:
        parts = ["content.xml"]
    out = []
    for part in parts:
        if part not in archive.namelist():
            continue
        root = ElementTree.fromstring(archive.read(part))
        for paragraph in root.iter():
            tag = paragraph.tag.rsplit("}", 1)[-1]
            if tag in ("p", "h"):     # w:p, a:p, text:p, text:h
                line = "".join(paragraph.itertext())
                if line.strip():
                    out.append(line.strip())
        if kind == "pptx":
            out.append("")             # a blank line between slides
    return "\n".join(out)


def _xlsx(data: bytes) -> str:
    import openpyxl
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise Unreadable("Classeur Excel illisible.") from None
    out = []
    for sheet in book.worksheets:
        out.append(f"[{sheet.title}]")
        for row in sheet.iter_rows(values_only=True):
            cells = [str(v).strip() for v in row if v is not None and str(v).strip()]
            if cells:
                out.append(" | ".join(cells))
    return "\n".join(out)


def _png(data: bytes) -> bytes:
    """Any photo as a PNG of at most 1600 px: lighter to send, enough to read."""
    from PIL import Image, ImageOps
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    except Exception:
        raise Unreadable("Image illisible.") from None
    image = image.convert("RGB")
    image.thumbnail((1600, 1600))
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text or "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ----------------------------------------------------------------------- vision
def _endpoint() -> str:
    url = os.environ.get("REASONER_URL", "")
    return url if url.endswith("/chat/completions") else "https://integrate.api.nvidia.com/v1/chat/completions"


def read_image(png: bytes) -> str:
    """The text of an image, read by the API's vision model."""
    key = os.environ.get("REASONER_API_KEY", "")
    if not key:
        raise Unreadable("La lecture des photos n'est pas configurée sur ce serveur.")
    body = {"model": VISION_MODEL, "temperature": 0, "max_tokens": 2000,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": VISION_PROMPT},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}]}]}
    request = urllib.request.Request(_endpoint(), data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            reply = json.load(response)
    except Exception:
        raise Unreadable("La photo n'a pas pu être lue pour l'instant : réessaie dans un moment.") from None
    return str(((reply.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


__all__ = ["read", "read_image", "kind_of", "Unreadable", "ACCEPTED", "MAX_BYTES"]
