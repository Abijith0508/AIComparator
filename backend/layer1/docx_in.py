"""docx -> Doc. The grid is exact, so every edge has conf 1.0 (steps 1-5 for docx)."""
import os

import docx
from docx.table import Table as DocxTable, _Cell
from docx.text.paragraph import Paragraph

from .edges import finalize
from .model import Cell, Doc, Refusal, Removed, Text, finish, kv_split, text_feat

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
OFF = {"0", "false", "off"}


def q(tag):
    return W + tag


def val(el, tag, attr="val"):
    x = el.find(q(tag)) if el is not None else None
    return None if x is None else x.get(q(attr))


def on(rpr, tag):
    """A toggle property (w:b, w:strike, ...) set on this run."""
    x = rpr.find(q(tag)) if rpr is not None else None
    return x is not None and x.get(q("val"), "true") not in OFF


def style_chain(style):
    while style is not None:
        yield style
        style = style.base_style


class Numbering:
    """Rebuilds auto-numbering ("1.", "a)") that paragraph.text leaves out."""

    def __init__(self, d):
        self.levels, self.count = {}, {}
        try:
            root = d.part.numbering_part.element
        except (KeyError, NotImplementedError, AttributeError):
            return
        abstract = {a.get(q("abstractNumId")): a for a in root.findall(q("abstractNum"))}
        for num in root.findall(q("num")):
            a = abstract.get(val(num, "abstractNumId"))
            if a is None:
                continue
            self.levels[num.get(q("numId"))] = {
                int(lvl.get(q("ilvl"))): (int(val(lvl, "start") or 1), val(lvl, "numFmt") or "decimal", val(lvl, "lvlText") or "")
                for lvl in a.findall(q("lvl"))
            }

    @staticmethod
    def _fmt(n, f):
        if f == "decimal":
            return str(n)
        if f in ("lowerLetter", "upperLetter"):
            s = chr(96 + (n - 1) % 26 + 1)
            return s.upper() if f == "upperLetter" else s
        if f in ("lowerRoman", "upperRoman"):
            out = ""
            for v, s in ((10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
                while n >= v:
                    out, n = out + s, n - v
            return out.upper() if f == "upperRoman" else out
        return None  # bullets and exotic formats: not rebuilt

    def next(self, num_id, ilvl):
        lv = self.levels.get(num_id)
        if not lv or ilvl not in lv:
            return None
        c = self.count.setdefault(num_id, {})
        c[ilvl] = c.get(ilvl, lv[ilvl][0] - 1) + 1
        for deeper in [k for k in c if k > ilvl]:
            del c[deeper]
        out = lv[ilvl][2]
        for k in range(ilvl + 1):
            s = self._fmt(c.get(k, lv.get(k, (1,))[0]), lv.get(k, (1, "decimal"))[1])
            if s is None:
                return None
            out = out.replace(f"%{k + 1}", s)
        return out or None


def num_pr(p: Paragraph):
    """(numId, ilvl) from the paragraph or its style chain."""
    for el in [p._p.pPr] + [s.element.pPr for s in style_chain(p.style)]:
        n = el.find(q("numPr")) if el is not None else None
        if n is not None and val(n, "numId") not in (None, "0"):
            return val(n, "numId"), int(val(n, "ilvl") or 0)
    return None


def para_runs(p_el):
    return p_el.xpath(".//w:r[not(ancestor::w:txbxContent)]")


def run_text(r):
    out = []
    for ch in r:
        if ch.tag == q("t"):
            out.append(ch.text or "")
        elif ch.tag == q("tab"):
            out.append("\t")
        elif ch.tag in (q("br"), q("cr")) and ch.get(q("type")) not in ("page", "column"):
            out.append("\n")
        elif ch.tag == q("noBreakHyphen"):
            out.append("-")
    return "".join(out)


class Reader:
    def __init__(self, path):
        self.doc = Doc(source=os.path.basename(path), format="docx")
        self.d = docx.Document(path)
        self.num = Numbering(self.d)
        try:
            normal = self.d.styles["Normal"].font.size
        except KeyError:
            normal = None
        dd = self.d.styles.element.xpath("./w:docDefaults/w:rPrDefault/w:rPr/w:sz/@w:val")
        self.body = normal.pt if normal else (int(dd[0]) / 2 if dd else 11.0)

    # ---- paragraph-level reading ----
    def para(self, p: Paragraph, where: str):
        """Visible text + run features of one paragraph; logs what it drops."""
        pieces, runs = [], []
        for r in para_runs(p._p):
            rpr = r.find(q("rPr"))
            t = run_text(r)
            if on(rpr, "vanish"):
                if t.strip():
                    self.doc.removed.append(Removed(t, None, None, f"hidden_text ({where})"))
                continue
            pieces.append(t)
            if t.strip():
                runs.append(rpr)
        for el in p._p.xpath(".//w:drawing | .//w:pict"):
            descr = el.xpath(".//wp:docPr/@descr") if el.tag == q("drawing") else []
            self.doc.removed.append(Removed(descr[0] if descr else "", None, None, f"image ({where})"))
        for tb in p._p.xpath(".//w:txbxContent"):
            t = "".join(run_text(r) for r in tb.xpath(".//w:r"))
            self.doc.removed.append(Removed(t, None, None, f"text_box_skipped ({where})"))
        text = "".join(pieces)
        npr = num_pr(p)
        prefix = self.num.next(*npr) if npr else None
        if prefix and text.strip():
            text = f"{prefix} {text}"
        return text, runs, prefix

    def run_feat(self, p: Paragraph, runs):
        styles = list(style_chain(p.style))

        def prop(tag, attr):
            """True if every visible run has the toggle, directly or via its paragraph style."""
            if not runs:
                return None
            inherited = next((getattr(s.font, attr) for s in styles if getattr(s.font, attr) is not None), False)
            return all(on(rpr, tag) if rpr is not None and rpr.find(q(tag)) is not None else bool(inherited)
                       for rpr in runs)

        def first(tag, attr="val"):
            for rpr in runs:
                v = val(rpr, tag, attr)
                if v:
                    return v
            return None

        sz = first("sz")
        size = int(sz) / 2 if sz else next((s.font.size.pt for s in styles if s.font.size), self.body)
        font = first("rFonts", "ascii") or next((s.font.name for s in styles if s.font.name), None)
        return {
            "bold": prop("b", "bold"),
            "italic": prop("i", "italic"),
            "caps": prop("caps", "all_caps"),
            "size_ratio": round(size / self.body, 2) if self.body else None,
            "font": font,
            "color": first("color"),
            "sup": any(val(rpr, "vertAlign") == "superscript" for rpr in runs if rpr is not None),
            "struck": any(on(rpr, "strike") or on(rpr, "dstrike") for rpr in runs),
            "style": p.style.name if p.style is not None else None,
        }

    @staticmethod
    def align(p: Paragraph):
        jc = val(p._p.pPr, "jc")
        if jc is None:
            jc = next((val(s.element.pPr, "jc") for s in style_chain(p.style) if val(s.element.pPr, "jc")), None)
        return {"center": "C", "right": "R", "end": "R"}.get(jc, "L")

    @staticmethod
    def heading_rank(p: Paragraph):
        name = p.style.name if p.style is not None else ""
        if name == "Title":
            return 0
        if name.startswith("Heading ") and name[8:].isdigit():
            return int(name[8:])
        lvl = val(p._p.pPr, "outlineLvl")
        return int(lvl) + 1 if lvl is not None else None

    # ---- blocks ----
    def text_block(self, p: Paragraph, n):
        text, runs, prefix = self.para(p, f"paragraph {n}")
        if not text.strip():
            return None
        f = self.run_feat(p, runs)
        tf = text_feat(text)
        feat = {**tf, **f, "caps": tf["caps"] or bool(f["caps"]), "kv": kv_split(text),
                "heading_rank": self.heading_rank(p), "align": self.align(p)}
        if prefix:
            feat["enum"] = prefix
        return Text(id=f"p0-x{n}", text=text, feat=feat, prov={"para_idx": n})

    def table_cells(self, t: DocxTable, ti):
        """Grid cells of one table, or a refusal reason."""
        tbl = t._tbl
        if tbl.xpath("./w:sdt | ./w:tr/w:sdt"):
            return None, "cells inside content controls (python-docx cannot see them)"
        # Resolve the grid from the XML: gridBefore/gridAfter and ragged rows are common in
        # Word forms; uncovered slots become empty cells flagged `pad`.
        trs = tbl.tr_lst
        anchors, at = {}, {}  # id(tc) -> [r, c, rs, cs, tc]; (r, c) -> id(tc)
        ncols = 0  # columns actually used (tblGrid may declare unused ones)
        for r, tr in enumerate(trs):
            c = tr.grid_before
            for tc in tr.tc_lst:
                span = tc.grid_span
                up = at.get((r - 1, c))
                if tc.vMerge == "continue" and up is not None and anchors[up][1] == c and anchors[up][3] == span:
                    key = up
                    anchors[key][2] = r - anchors[key][0] + 1
                else:
                    key = id(tc)
                    anchors[key] = [r, c, 1, span, tc]
                for k in range(c, c + span):
                    at[(r, k)] = key
                c += span
            ncols = max(ncols, c)
        nrows = len(trs)
        cells = []
        for r in range(nrows):
            for c in range(ncols):
                if (r, c) not in at:
                    cells.append(Cell(id="", r=r, c=c, rs=1, cs=1, text="", flags=["pad"], feat={"shape": "empty"},
                                      prov={"table_idx": ti, "row": r, "col": c}))
        for r, c, rs, cs, tc in anchors.values():
            cell = _Cell(tc, t)
            for k, sub in enumerate(cell.tables):
                self.nested.append((sub, f"{ti}n{len(self.nested)}", (r, c)))
            texts, runs, align, pfeat = [], [], None, {}
            for pi, p in enumerate(cell.paragraphs):
                text, prun, _ = self.para(p, f"table {ti} r{r}c{c}")
                texts.append(text)
                if text.strip() and align is None:
                    align, pfeat = self.align(p), self.run_feat(p, prun)
                runs += prun
            while texts and not texts[-1].strip():
                texts.pop()
            text = "\n".join(texts)
            tcpr = tc.tcPr
            fill = val(tcpr, "shd", "fill") if tcpr is not None else None
            bottom = tc.xpath("./w:tcPr/w:tcBorders/w:bottom/@w:sz")
            trpr = tc.getparent().trPr
            flags = []
            if pfeat.get("struck"):
                flags.append("struck")
            if tc.xpath(".//w:commentReference"):
                flags.append("comment")
            if tc.xpath(".//w:fldSimple | .//w:instrText"):
                flags.append("field")
            if tc.xpath(".//w:drawing | .//w:pict"):
                flags.append("had_image")
            if tc.xpath("./w:tbl"):
                flags.append("has_table")  # its content is a separate table block, see Table.notes
            ind = tc.xpath("./w:p[1]/w:pPr/w:ind/@w:left") or tc.xpath("./w:p[1]/w:pPr/w:ind/@w:start")
            tf = text_feat(text)
            feat = {
                **tf,
                **{k: v for k, v in pfeat.items() if k != "struck"},
                "caps": tf["caps"] or bool(pfeat.get("caps")),
                "fill": None if fill in (None, "auto", "FFFFFF") else fill,
                "align": align if text.strip() else None,
                "indent": int(ind[0]) / 20 if ind else 0.0,
                "repeat_hdr": trpr is not None and trpr.find(q("tblHeader")) is not None and on(trpr, "tblHeader"),
                "border_bottom_w": int(bottom[0]) / 8 if bottom else None,
            }
            if not text.strip():
                for k in ("bold", "italic", "caps", "size_ratio", "font", "color", "style"):
                    feat[k] = None
            cells.append(Cell(id="", r=r, c=c, rs=rs, cs=cs, text=text, flags=flags, feat=feat,
                              prov={"table_idx": ti, "row": r, "col": c}))
        return (cells, ncols), None

    def read(self):
        body = self.d.element.body
        if body.xpath(".//w:ins | .//w:del | .//w:moveFrom | .//w:moveTo"):
            self.doc.refusals.append(Refusal("document", "tracked changes present; accept or reject them first"))
            return self.doc
        if body.xpath("./w:sdt"):
            self.doc.refusals.append(Refusal("body", "content inside content controls (w:sdt) is not read"))
        items = []  # Text | ("table", cells, ncols, ti)
        pn = ti = 0
        only_empty = False  # only empty paragraphs since the last table?
        for it in self.d.iter_inner_content():
            if isinstance(it, Paragraph):
                blk = self.text_block(it, pn)
                pn += 1
                if blk:
                    items.append(blk)
                    only_empty = False
                continue
            self.nested = []
            got, why = self.table_cells(it, ti)
            if why:
                self.doc.refusals.append(Refusal(f"table {ti}", why))
            elif items and only_empty and isinstance(items[-1], tuple) and self.join(items[-1], got, ti):
                pass
            else:
                items.append(("table", *got, ti))
            # a table inside a cell becomes its own block right after its parent (depth-first)
            k = 0
            while k < len(self.nested):
                sub, name, (pr, pc) = self.nested[k]
                k += 1
                sgot, swhy = self.table_cells(sub, name)
                if swhy:
                    self.doc.refusals.append(Refusal(f"table {name}", swhy))
                else:
                    items.append(("table", *sgot, name, f"nested in table {ti} r{pr}c{pc}"))
            ti += 1
            only_empty = True
        for it in items:
            if isinstance(it, tuple):
                _, cells, _, n, *note = it
                self.doc.blocks += finalize(f"p0-t{n}", cells, notes=note)
            else:
                self.doc.blocks.append(it)
        return finish(self.doc, self.body)

    def join(self, prev, got, ti):
        """An author-split table: same column count and identical first row."""
        _, pcells, pcols, *_ = prev
        cells, ncols = got
        head = lambda cs: [(c.c, c.cs, c.text) for c in sorted(cs, key=lambda c: c.c) if c.r == 0]
        if ncols != pcols or head(cells) != head(pcells):
            return False
        off = max(c.r + c.rs for c in pcells) - 1  # new row 0 is dropped
        for c in cells:
            if c.r == 0:
                self.doc.removed.append(Removed(c.text, None, None, f"repeated_header (table {ti})"))
                continue
            c.r += off
            pcells.append(c)
        for c in pcells:
            if c.r == 0:
                c.feat["repeat_hdr"] = True
        return True


def extract_docx(path) -> Doc:
    try:
        return Reader(path).read()
    except Exception as e:  # corrupt or unsupported package
        doc = Doc(source=os.path.basename(path), format="docx")
        doc.refusals.append(Refusal("file", f"cannot read docx: {type(e).__name__}: {e}"))
        return doc
