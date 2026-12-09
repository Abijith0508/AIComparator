"""Builds docx fixtures in code and renders them to PDF with LibreOffice, so the docx
is the ground truth for the PDF flow. Run directly: python tests/make_fixtures.py OUTDIR"""
import os
import shutil
import subprocess
import sys

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from PIL import Image

COMPANY = "ACME Trading Pvt Ltd"


def field(par, code):
    f = OxmlElement("w:fldSimple")
    f.set(qn("w:instr"), code)
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "1"
    r.append(t)
    f.append(r)
    par._p.append(f)


def chrome(doc, logo):
    """Company name + logo in the header, 'Page X of Y' in the footer."""
    sec = doc.sections[0]
    hp = sec.header.paragraphs[0]
    hp.add_run().add_picture(logo, width=Pt(40))
    hp.add_run("  " + COMPANY)
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fp.add_run("Page ")
    field(fp, "PAGE")
    fp.add_run(" of ")
    field(fp, "NUMPAGES")


def shade(cell, fill="D9D9D9"):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(shd)


def put(cell, text, bold=False, align=None, strike=False, sup=None):
    p = cell.paragraphs[0]
    r = p.add_run(text)
    r.bold = bold
    r.font.strike = strike
    if sup:
        s = p.add_run(sup)
        s.bold = bold
        s.font.superscript = True
    if align == "R":
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    elif align == "C":
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER


def repeat_header(row):
    trpr = row._tr.get_or_add_trPr()
    trpr.append(OxmlElement("w:tblHeader"))


def basic(path, logo):
    d = Document()
    chrome(d, logo)
    d.add_heading("Purchase Order Summary", level=1)
    d.add_paragraph("Invoice No: INV-2024-001")
    d.add_paragraph("Date: 15/03/2024")
    t = d.add_table(rows=5, cols=5)
    t.style = "Table Grid"
    for i, (h, sup) in enumerate([("Item Code", None), ("Description", None), ("Qty", None), ("Rate", "1"), ("Amount", None)]):
        put(t.cell(0, i), h, bold=True, sup=sup)
        shade(t.cell(0, i))
    rows = [
        ("A-100", "Steel bolt M8", "1,000", "12.50", "12,500.00"),
        ("A-101", "Hex head stainless steel bolt with nylon lock nut and washer set", "250", "40.00", "10,000.00"),
        ("A-102", "Flat washer", "500", "2.00", "1,000.00"),
        ("A-103", "Spring washer", "300", "1.50", "450.00"),
    ]
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row):
            put(t.cell(r, c), v, align="R" if c >= 2 else None, strike=(r == 3 and c == 3))
    for c, w in enumerate([60, 140, 50, 50, 70]):
        for cell in t.columns[c].cells:
            cell.width = Pt(w)
    d.add_paragraph("Note: rates exclude GST.")
    d.add_heading("Delivery Details", level=2)
    t2 = d.add_table(rows=4, cols=4)
    t2.style = "Table Grid"
    a = t2.cell(0, 0).merge(t2.cell(1, 0))
    put(a, "Item", bold=True)
    w = t2.cell(0, 1).merge(t2.cell(0, 2))
    put(w, "Weight (kg)", bold=True, align="C")
    rmk = t2.cell(0, 3).merge(t2.cell(1, 3))
    put(rmk, "Remarks", bold=True)
    put(t2.cell(1, 1), "Net", bold=True)
    put(t2.cell(1, 2), "Gross", bold=True)
    for r, row in enumerate([("A-100", "8.0", "8.5", "OK"), ("A-101", "12.25", "13.00", "Fragile")], 2):
        for c, v in enumerate(row):
            put(t2.cell(r, c), v)
    d.add_paragraph("Grouped by category:")
    t3 = d.add_table(rows=4, cols=3)
    t3.style = "Table Grid"
    for c, h in enumerate(["Category", "Item", "Qty"]):
        put(t3.cell(0, c), h, bold=True)
    f = t3.cell(1, 0).merge(t3.cell(2, 0))
    put(f, "Fasteners")
    put(t3.cell(3, 0), "Tools")
    for r, (i, q) in enumerate([("Bolt", "10"), ("Nut", "20"), ("Spanner", "2")], 1):
        put(t3.cell(r, 1), i)
        put(t3.cell(r, 2), q, align="R")
    d.save(path)


def long(path, logo):
    d = Document()
    chrome(d, logo)
    d.add_paragraph("Packing list")
    t = d.add_table(rows=121, cols=4)
    t.style = "Table Grid"
    for c, h in enumerate(["Line", "Item Code", "Pieces", "Weight"]):
        put(t.cell(0, c), h, bold=True)
        shade(t.cell(0, c))
    repeat_header(t.rows[0])
    for r in range(1, 121):
        for c, v in enumerate([str(r), f"B-{1000 + r}", str(r * 3), f"{r * 1.5:.2f}"]):
            put(t.cell(r, c), v, align="R" if c >= 2 else None)
    d.add_paragraph("End of list.")
    d.save(path)


def borderless(path, logo):
    d = Document()
    chrome(d, logo)
    d.add_paragraph("Shipment summary")
    t = d.add_table(rows=5, cols=3)  # default table style: no borders
    for r, row in enumerate([("Port", "Containers", "Weight"), ("Chennai", "4", "52,000"), ("Mumbai", "2", "26,500"),
                             ("Kolkata", "1", "13,100"), ("Total", "7", "91,600")]):
        for c, v in enumerate(row):
            put(t.cell(r, c), v, bold=(r == 0), align="R" if c >= 1 else None)
    d.add_paragraph("Figures are provisional.")
    d.save(path)


def tracked(path, logo):
    d = Document()
    p = d.add_paragraph("Quantity: ")
    ins = OxmlElement("w:ins")
    ins.set(qn("w:id"), "1")
    ins.set(qn("w:author"), "x")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "500"
    r.append(t)
    ins.append(r)
    p._p.append(ins)
    d.save(path)


def to_pdf(docx_paths, outdir, profile):
    subprocess.run(["soffice", f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", "pdf",
                    "--outdir", outdir, *docx_paths], check=True, capture_output=True, timeout=180)


def encrypted_pdf(src_docx, outdir, profile):
    """A PDF with an open password, exported by LibreOffice."""
    opts = ('pdf:writer_pdf_Export:{"EncryptFile":{"type":"boolean","value":"true"},'
            '"DocumentOpenPassword":{"type":"string","value":"secret"}}')
    tmp = os.path.join(outdir, "enc")
    os.makedirs(tmp, exist_ok=True)
    src = os.path.join(tmp, "encrypted.docx")
    shutil.copy(src_docx, src)
    subprocess.run(["soffice", f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", opts,
                    "--outdir", tmp, src], check=True, capture_output=True, timeout=180)
    return os.path.join(tmp, "encrypted.pdf")


def build(outdir):
    os.makedirs(outdir, exist_ok=True)
    logo = os.path.join(outdir, "logo.png")
    Image.new("RGB", (60, 60), (200, 30, 30)).save(logo)
    Image.new("RGB", (850, 1100), (240, 240, 240)).save(os.path.join(outdir, "image_only.pdf"))
    paths = {}
    for fn in (basic, long, borderless, tracked):
        p = os.path.join(outdir, fn.__name__ + ".docx")
        fn(p, logo)
        paths[fn.__name__] = p
    profile = os.path.join(outdir, "lo-profile")
    to_pdf([paths[k] for k in ("basic", "long", "borderless")], outdir, profile)
    try:
        paths["encrypted"] = encrypted_pdf(paths["basic"], outdir, profile)
    except subprocess.CalledProcessError:
        paths["encrypted"] = None
    return outdir


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else "fixtures"))
