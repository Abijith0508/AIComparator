"""Layer 1: docx / digital PDF -> structured Doc objects (see CLAUDE.md)."""
import os
import zipfile

from .model import Doc, Refusal


def detect(path):
    """Format from magic bytes, never the extension."""
    with open(path, "rb") as f:
        head = f.read(5)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
    return None


def extract(path) -> Doc:
    fmt = detect(path)
    if fmt == "pdf":
        from .pdf_in import extract_pdf
        return extract_pdf(path)
    if fmt == "docx":
        from .docx_in import extract_docx
        return extract_docx(path)
    doc = Doc(source=os.path.basename(path), format="unknown")
    doc.refusals.append(Refusal("file", "not a .docx or PDF (checked by content, not extension)"))
    return doc


def overlays(path, doc):
    if doc.format != "pdf":
        return []
    from .pdf_in import overlays as pdf_overlays
    return pdf_overlays(path, doc)
