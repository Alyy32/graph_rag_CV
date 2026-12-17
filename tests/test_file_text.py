"""Files a student gives the CV assistant, read as text (src/cv_pipeline/file_text.py)."""
import io
import zipfile

import pytest

from src.cv_pipeline import file_text
from src.cv_pipeline.file_text import Unreadable, read

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def _zip(parts: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return out.getvalue()


def no_vision(png: bytes) -> str:
    raise AssertionError("the vision model must not be called for this file")


def test_word_paragraphs_in_order():
    doc = (f'<w:document {W}><w:body>'
           '<w:p><w:r><w:t>Rapport de stage</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>Analyse de </w:t></w:r><w:r><w:t>50 000 commandes</w:t></w:r></w:p>'
           '</w:body></w:document>')
    out = read("rapport.docx", _zip({"word/document.xml": doc}), vision=no_vision)
    assert out["kind"] == "docx"
    assert out["text"] == "Rapport de stage\nAnalyse de 50 000 commandes"


def test_powerpoint_slides_in_number_order():
    def slide(text):
        return f'<p:sld xmlns:p="x" {A}><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:sld>'
    data = _zip({"ppt/slides/slide10.xml": slide("Résultats"), "ppt/slides/slide2.xml": slide("Méthode"),
                 "ppt/slides/slide1.xml": slide("Projet GraphRAG")})
    text = read("soutenance.pptx", data, vision=no_vision)["text"]
    assert text.index("Projet GraphRAG") < text.index("Méthode") < text.index("Résultats")


def test_libreoffice_text():
    content = ('<office:document-content xmlns:office="o" xmlns:text="t">'
               '<text:h>Projet</text:h><text:p>Moteur de recherche</text:p></office:document-content>')
    assert read("projet.odt", _zip({"content.xml": content}), vision=no_vision)["text"] == "Projet\nMoteur de recherche"


def test_excel_cells():
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    book.active.title = "Notes"
    book.active.append(["Matière", "Note"])
    book.active.append(["Machine learning", 17])
    out = io.BytesIO()
    book.save(out)
    text = read("notes.xlsx", out.getvalue(), vision=no_vision)["text"]
    assert "[Notes]" in text and "Machine learning | 17" in text


def test_plain_text_and_its_encoding():
    assert read("notes.txt", "Bénévole à l'association".encode("cp1252"), vision=no_vision)["text"] == \
        "Bénévole à l'association"


def test_photo_goes_to_the_vision_model_as_png():
    pil = pytest.importorskip("PIL.Image")
    photo = io.BytesIO()
    pil.new("RGB", (3000, 1000), "white").save(photo, "JPEG")
    seen = []

    def vision(png):
        seen.append(png)
        return "Certificat Deep Learning Fundamentals"
    out = read("certificat.jpg", photo.getvalue(), vision=vision)
    assert out == {"name": "certificat.jpg", "kind": "image", "text": "Certificat Deep Learning Fundamentals"}
    shrunk = pil.open(io.BytesIO(seen[0]))
    assert shrunk.format == "PNG" and max(shrunk.size) <= 1600


def test_pdf_with_text_is_read_without_the_vision_model():
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    document.new_page().insert_text((72, 72), "Projet de fin d'etudes : recherche semantique sur 2 000 documents "
                                              "avec des embeddings multilingues et un graphe Neo4j.")
    text = read("pfe.pdf", document.tobytes(), vision=no_vision)["text"]
    assert "recherche semantique" in text


def test_scanned_pdf_is_read_page_by_page():
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    document.new_page()
    document.new_page()
    pages = []
    text = read("scan.pdf", document.tobytes(), vision=lambda png: pages.append(png) or f"page {len(pages)}")["text"]
    assert len(pages) == 2 and text == "page 1\n\npage 2"


@pytest.mark.parametrize("name, data, message", [
    ("vide.txt", b"", "vide"),
    ("film.mp4", b"\x00\x00\x00 ftypisom", "non pris en charge"),
    ("gros.txt", b"a" * (file_text.MAX_BYTES + 1), "trop lourd"),
    ("casse.docx", b"PK not a zip", "abîmé"),
])
def test_unreadable_files_say_why(name, data, message):
    with pytest.raises(Unreadable, match=message):
        read(name, data, vision=no_vision)


def test_attached_files_are_a_source_for_the_chat(monkeypatch):
    """A fact from an attached file passes the check; the model is told the files are the student's."""
    from src.cv_pipeline import resume_agent
    seen = {}

    def ask(reasoner, system, user, schema):
        seen["prompt"] = user
        return {"message": "ok", "operations": [], "questions": []}
    monkeypatch.setattr(resume_agent, "_ask_json", ask)
    files = [{"name": "certificat.jpg", "text": "Certificat NVIDIA Deep Learning Fundamentals"}]
    resume_agent.propose({"header": {"full_name": "Camille"}}, [{"role": "user", "content": "ajoute ma certification"}],
                         reasoner=None, files=files)
    assert "DOCUMENTS FOURNIS PAR L'ÉTUDIANT" in seen["prompt"]
    assert "Certificat NVIDIA Deep Learning Fundamentals" in seen["prompt"]
