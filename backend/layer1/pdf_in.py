"""digital PDF -> Doc: intake checks, noise removal, cells, stitching (steps 1-3, 5).
Edges and confidence are step 4 (edges.py)."""
import io
import os
import re
from collections import Counter

import pdfplumber

from .edges import finalize
from .model import TOL, Cell, Doc, Refusal, Removed, Text, finish, kv_split, median, text_feat

PAGE_NO = re.compile(r"^(page\s*)?\d+(\s*(of|/)\s*\d+)?$", re.I)


# ---------------- small helpers ----------------

def color_hex(c):
    if c is None or isinstance(c, str):
        return None
    try:
        c = [float(x) for x in c]
    except (TypeError, ValueError):
        return None
    if len(c) == 1:
        c = c * 3
    elif len(c) == 4:  # CMYK
        k = c[3]
        c = [(1 - x) * (1 - k) for x in c[:3]]
    elif len(c) != 3:
        return None
    return "".join(f"{round(max(0.0, min(1.0, x)) * 255):02X}" for x in c)


def lightness(h):
    return None if not h else sum(int(h[i:i + 2], 16) for i in (0, 2, 4)) / 765


def font_base(name):
    return (name or "").split("+", 1)[-1]


def is_bold(name):
    n = (name or "").lower()
    return any(k in n for k in ("bold", "black", "heavy", "semibold", "demi"))


def is_italic(name):
    n = (name or "").lower()
    return "italic" in n or "oblique" in n


def r2(b):
    return [round(float(v), 2) for v in b]


def union(objs):
    return (min(o["x0"] for o in objs), min(o["top"] for o in objs),
            max(o["x1"] for o in objs), max(o["bottom"] for o in objs))


def inside(pt, b):
    return b[0] <= pt[0] <= b[2] and b[1] <= pt[1] <= b[3]


def center(o):
    return ((o["x0"] + o["x1"]) / 2, (o["top"] + o["bottom"]) / 2)


def snap(vals, tol):
    vals = sorted(vals)
    groups = [[vals[0]]]
    for v in vals[1:]:
        if v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def nearest(bounds, v):
    return min(range(len(bounds)), key=lambda i: abs(bounds[i] - v))


# ---------------- lines and segments ----------------

def make_lines(words):
    """Group words into visual lines (vertical overlap >= half the smaller height)."""
    lines = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        hit = None
        for ln in reversed(lines[-4:]):
            ov = min(ln["bottom"], w["bottom"]) - max(ln["top"], w["top"])
            if ov >= 0.5 * min(ln["bottom"] - ln["top"], w["bottom"] - w["top"]):
                hit = ln
                break
        if hit is None:
            hit = {"words": [], "top": w["top"], "bottom": w["bottom"]}
            lines.append(hit)
        hit["words"].append(w)
        hit["top"], hit["bottom"] = min(hit["top"], w["top"]), max(hit["bottom"], w["bottom"])
    for ln in lines:
        ln["words"].sort(key=lambda w: w["x0"])
        ln["x0"], ln["x1"] = ln["words"][0]["x0"], max(w["x1"] for w in ln["words"])
        ln["text"] = " ".join(w["text"] for w in ln["words"])
        ln["size"] = max(c["size"] for w in ln["words"] for c in w["chars"])
        ln["bold"] = all(is_bold(c["fontname"]) for w in ln["words"] for c in w["chars"] if c["text"].strip())
        ln["segs"] = segments(ln)
    return sorted(lines, key=lambda ln: ln["top"])


def segments(ln):
    """Split a line into cell-like segments at gaps wider than seg_gap_em * font size."""
    segs, cur = [], [ln["words"][0]]
    for a, b in zip(ln["words"], ln["words"][1:]):
        size = max(c["size"] for c in a["chars"] + b["chars"])
        if b["x0"] - a["x1"] > TOL["seg_gap_em"] * size:
            segs.append(cur)
            cur = []
        cur.append(b)
    segs.append(cur)
    return [{"words": s, "x0": s[0]["x0"], "x1": max(w["x1"] for w in s)} for s in segs]


def text_of(words):
    return "\n".join(ln["text"] for ln in make_lines(words)) if words else ""


# ---------------- per-page preparation ----------------

def check_page(page):
    if page.rotation % 360:
        return f"rotated page ({page.rotation} degrees)"
    chars = page.chars
    if not chars:
        return "no text layer (image-only or empty page)"
    bad = sum("cid:" in c["text"] or "�" in c["text"] for c in chars)
    if bad > TOL["cid_frac"] * len(chars):
        return f"broken font mapping: {bad}/{len(chars)} glyphs unreadable"
    area = page.width * page.height
    for im in page.images:
        if (im["x1"] - im["x0"]) * (im["bottom"] - im["top"]) >= TOL["image_page_frac"] * area:
            return "page is mostly one image (a scan in disguise?)"
    return None


def prepare(page, pno, body, doc):
    p = page.dedupe_chars()
    W, H = p.width, p.height
    fills = [r for r in p.rects if r.get("fill") and color_hex(r.get("non_stroking_color")) not in (None, "FFFFFF")
             and (r["x1"] - r["x0"]) * (r["bottom"] - r["top"]) < 0.5 * W * H]
    bad, removed = set(), {}
    for o in p.chars:
        col = color_hex(o.get("non_stroking_color"))
        reason = None
        if not o.get("upright", True):
            reason = "watermark"
        elif o["size"] >= 3 * body and (lightness(col) or 0) > 0.6:
            reason = "watermark"
        elif o["size"] < 1 or o["x1"] < 0 or o["x0"] > W or o["bottom"] < 0 or o["top"] > H:
            reason = "invisible_text"
        elif col == "FFFFFF" and not any(inside(center(o), (f["x0"], f["top"], f["x1"], f["bottom"])) for f in fills):
            reason = "invisible_text"
        if reason:
            bad.add((o["x0"], o["top"], o["text"]))
            removed.setdefault(reason, []).append(o)
    for reason, objs in sorted(removed.items()):
        doc.removed.append(Removed("".join(o["text"] for o in objs), pno, r2(union(objs)), reason))
    fp = p.filter(lambda o: o.get("object_type") != "char" or (o["x0"], o["top"], o["text"]) not in bad)
    for im in p.images:
        doc.removed.append(Removed(im.get("name") or "", pno, r2(union([im])), "image"))
    # pdfplumber's default tolerances are 3pt, fine for ~10pt text but they merge the lines of
    # small text (4pt fonts, 5pt leading) and interleave their letters: scale to the char size.
    size = median([c["size"] for c in fp.chars], 10.0)
    words = [w for w in fp.extract_words(return_chars=True, x_tolerance=TOL["word_x"] * size,
                                          y_tolerance=TOL["word_y"] * size) if w["text"].strip()]
    return {
        "pno": pno, "page": fp, "W": W, "H": H, "words": words, "fills": fills,
        "tables": fp.find_tables(),
        "images": [union([im]) for im in p.images],
        "hedges": [e for e in p.edges if e["orientation"] == "h"],
        "vedges": [e for e in p.edges if e["orientation"] == "v"],
    }


def margin_noise(pages, doc):
    """Drop running headers/footers (margin lines repeated at the same position on most
    pages) and page numbers. Lines inside ruled tables are never candidates: a repeated
    table header row is handled by stitching, not deleted as page noise."""
    n = len(pages)
    tops, margin = {}, []
    for pg in pages:
        boxes = [t.bbox for t in pg["tables"]]
        for ln in make_lines(pg["words"]):
            if any(inside(center(ln), b) for b in boxes):
                continue
            band = "header" if ln["top"] < TOL["margin_frac"] * pg["H"] else \
                "footer" if ln["bottom"] > (1 - TOL["margin_frac"]) * pg["H"] else None
            if band:
                key = (band, re.sub(r"\d+", "#", " ".join(ln["text"].lower().split())))
                tops.setdefault(key, {})[pg["pno"]] = ln["top"]
                margin.append((pg, ln, key))
    repeated = set()
    for key, by_page in tops.items():
        ref = median(list(by_page.values()))
        if n >= 2 and sum(abs(t - ref) <= 3 for t in by_page.values()) >= max(2, TOL["repeat_frac"] * n):
            repeated.add(key)
    for pg, ln, key in margin:
        if PAGE_NO.match(ln["text"].strip()):
            reason = "page_no"
        elif key in repeated:
            reason = key[0]
        else:
            continue  # single page / not repeated: keep it as ordinary text
        ids = {id(w) for w in ln["words"]}
        pg["words"] = [w for w in pg["words"] if id(w) not in ids]
        doc.removed.append(Removed(ln["text"], pg["pno"], r2(union(ln["words"])), reason))


# ---------------- cells ----------------

def char_feat(words, box, align_box, pg, body):
    chars = [c for w in words for c in w["chars"] if c["text"].strip()]
    feat = {"fill": None, "bold": None, "italic": None, "size_ratio": None, "font": None, "color": None,
            "sup": False, "align": None, "indent": None, "border_bottom_w": None, "repeat_hdr": False}
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    barea = max((box[2] - box[0]) * (box[3] - box[1]), 1e-6)
    for f in pg["fills"]:
        farea = (f["x1"] - f["x0"]) * (f["bottom"] - f["top"])
        if inside((cx, cy), (f["x0"], f["top"], f["x1"], f["bottom"])) and farea <= 2.5 * barea:
            feat["fill"] = color_hex(f.get("non_stroking_color"))
    under = [e for e in pg["hedges"] if abs(e["top"] - box[3]) <= 1.5
             and min(e["x1"], box[2]) - max(e["x0"], box[0]) >= 0.5 * (box[2] - box[0])]
    if under:
        feat["border_bottom_w"] = round(max(e.get("linewidth") or 0 for e in under), 2)
    if not chars:
        return feat
    sizes = [c["size"] for c in chars]
    mx = max(sizes)
    base = max(c["bottom"] for c in chars if c["size"] >= 0.9 * mx)
    tx0, tx1 = min(c["x0"] for c in chars), max(c["x1"] for c in chars)
    lgap, rgap = tx0 - align_box[0], align_box[2] - tx1
    if align_box[2] - align_box[0] - (tx1 - tx0) < 4:
        align = None  # text fills the cell: alignment unobservable
    elif abs(lgap - rgap) <= 2:
        align = "C"
    else:
        align = "L" if lgap < rgap else "R"
    feat.update(
        bold=all(is_bold(c["fontname"]) for c in chars),
        italic=all(is_italic(c["fontname"]) for c in chars),
        size_ratio=round(median(sizes) / body, 2),
        font=Counter(font_base(c["fontname"]) for c in chars).most_common(1)[0][0],
        color=Counter(color_hex(c.get("non_stroking_color")) for c in chars).most_common(1)[0][0],
        sup=any(c["size"] < 0.8 * mx and c["bottom"] < base - 0.15 * mx for c in chars),
        align=align,
        indent=round(tx0 - align_box[0], 1),
    )
    return feat


def struck(w, pg):
    h, ww = w["bottom"] - w["top"], w["x1"] - w["x0"]
    return any(e["x0"] <= w["x0"] + 0.2 * ww and e["x1"] >= w["x1"] - 0.2 * ww
               and w["top"] + 0.3 * h <= e["top"] <= w["bottom"] - 0.3 * h for e in pg["hedges"])


def make_cell(words, r, c, rs, cs, box, align_box, pg, body):
    text = text_of(words)
    flags = []
    if any(struck(w, pg) for w in words):
        flags.append("struck")
    if any(min(b[2], box[2]) > max(b[0], box[0]) and min(b[3], box[3]) > max(b[1], box[1]) for b in pg["images"]):
        flags.append("had_image")
    feat = {**text_feat(text), **char_feat(words, box, align_box, pg, body)}
    cell = Cell(id="", r=r, c=c, rs=rs, cs=cs, text=text, flags=flags, feat=feat,
                prov={"page": pg["pno"], "bbox": r2(box)})
    cell._vbox = tuple(box)  # virtual (stacked-pages) box, shifted when stitching
    cell._tbox = union(words) if words else None
    return cell


class Raw:
    """A table part before stitching and edge scoring."""

    def __init__(self, cells, ruled, xb, xgap, ygap, pg):
        self.cells, self.ruled, self.xb = cells, ruled, xb
        self.xgap, self.ygap, self.cont = xgap, ygap, {}
        self.n_rows = max(c.r + c.rs for c in cells)
        self.n_cols = len(xb) - 1
        self.pno, self.notes = pg["pno"], []
        self.top = min(c._vbox[1] for c in cells)
        self.bottom = max(c._vbox[3] for c in cells)
        self.x0 = min(c._vbox[0] for c in cells)


def ruled_tables(pg, body):
    out, used = [], set()
    for t in pg["tables"]:
        boxes = [b for b in t.cells if b]
        if len(boxes) < 2:
            continue
        xb = snap([b[0] for b in boxes] + [b[2] for b in boxes], TOL["snap"])
        yb = snap([b[1] for b in boxes] + [b[3] for b in boxes], TOL["snap"])
        cells, taken, mine = [], set(), set()
        for b in sorted(boxes, key=lambda b: (b[1], b[0])):
            c0, c1, r0, r1 = nearest(xb, b[0]), nearest(xb, b[2]), nearest(yb, b[1]), nearest(yb, b[3])
            if c1 <= c0 or r1 <= r0 or (r0, c0) in taken:
                continue
            taken.add((r0, c0))
            ws = [w for w in pg["words"] if id(w) not in used | mine and inside(center(w), b)]
            mine |= {id(w) for w in ws}
            cells.append(make_cell(ws, r0, c0, r1 - r0, c1 - c0, b, b, pg, body))
        if len(cells) >= 2:  # otherwise not really a table: its words stay in the text flow
            used |= mine
            out.append(Raw(cells, True, xb, [0.0] * (len(xb) - 2), [0.0] * (len(yb) - 2), pg))
    rest = [w for w in pg["words"] if id(w) not in used]
    return out, rest


def borderless_tables(lines, pg, body):
    """Runs of >= 2 multi-segment lines whose segments align into columns."""
    regions, text_lines = [], []
    cur = None

    def overlaps(seg, bands):
        return [i for i, b in enumerate(bands) if min(seg["x1"], b[1]) - max(seg["x0"], b[0]) > 0]

    def add_bands(bands, segs):
        for s in segs:
            bands.append([s["x0"], s["x1"]])
        bands.sort()
        merged = []
        for b in bands:
            if merged and b[0] <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b[1])
            else:
                merged.append(list(b))
        return merged

    def close():
        nonlocal cur
        if cur and sum(k == "multi" for k, _ in cur["rows"]) >= 2:
            regions.append(cur)
        elif cur:
            text_lines.extend(ln for _, ln in cur["rows"])
        cur = None

    for ln in lines:
        segs, h = ln["segs"], ln["bottom"] - ln["top"]
        if len(segs) >= 2:
            ok = cur and ln["top"] - cur["bottom"] <= TOL["row_gap"] * h and \
                sum(bool(overlaps(s, cur["bands"])) for s in segs) >= len(segs) / 2
            if not ok:
                close()
                cur = {"rows": [], "bands": []}
            cur["rows"].append(("multi", ln))
            cur["bands"] = add_bands(cur["bands"], segs)
            cur["bottom"] = ln["bottom"]
        elif cur and ln["top"] - cur["bottom"] <= TOL["wrap_gap"] * h and \
                any(i > 0 for i in overlaps(segs[0], cur["bands"])):
            cur["rows"].append(("wrap", ln))
            cur["bottom"] = ln["bottom"]
        else:
            close()
            text_lines.append(ln)
    close()

    tables = []
    for reg in regions:
        t = region_table(reg, pg, body)
        if t:
            tables.append(t)
        else:
            text_lines.extend(ln for _, ln in reg["rows"])
    return tables, sorted(text_lines, key=lambda ln: ln["top"])


def region_table(reg, pg, body):
    multis = [ln for k, ln in reg["rows"] if k == "multi"]
    counts = Counter(len(ln["segs"]) for ln in multis)
    k = max(counts, key=lambda n: (counts[n], n))
    modal = [ln for ln in multis if len(ln["segs"]) == k]
    bands = [(min(ln["segs"][i]["x0"] for ln in modal), max(ln["segs"][i]["x1"] for ln in modal)) for i in range(k)]
    if any(bands[i][1] >= bands[i + 1][0] for i in range(k - 1)):
        return None  # columns overlap: not a clean grid, keep as text
    rows = []  # list of {col: [c, cs, words]} plus line extents
    for kind, ln in reg["rows"]:
        if kind == "multi":
            row = {"cells": {}, "top": ln["top"], "bottom": ln["bottom"]}
            rows.append(row)
        else:
            row = rows[-1]
            row["bottom"] = max(row["bottom"], ln["bottom"])
        for seg in ln["segs"]:
            cols = [i for i, b in enumerate(bands) if min(seg["x1"], b[1]) - max(seg["x0"], b[0]) > 0]
            if not cols:
                mid = (seg["x0"] + seg["x1"]) / 2
                cols = [min(range(k), key=lambda i: abs((bands[i][0] + bands[i][1]) / 2 - mid))]
            c0, c1 = min(cols), max(cols)
            hit = next((v for v in row["cells"].values() if v[0] <= c1 and c0 < v[0] + v[1]), None)
            if hit:  # same column twice in a row (or a wrapped line): extend that cell
                lo, hi = min(hit[0], c0), max(hit[0] + hit[1] - 1, c1)
                del row["cells"][hit[0]]
                row["cells"][lo] = [lo, hi - lo + 1, hit[2] + seg["words"]]
            else:
                row["cells"][c0] = [c0, c1 - c0 + 1, list(seg["words"])]
    xb = [bands[0][0]] + [(bands[i][1] + bands[i + 1][0]) / 2 for i in range(k - 1)] + [bands[-1][1]]
    yb = [rows[0]["top"]] + [(rows[i]["bottom"] + rows[i + 1]["top"]) / 2 for i in range(len(rows) - 1)] + [rows[-1]["bottom"]]
    cells = []
    for r, row in enumerate(rows):
        covered = set()
        for c0, cs, words in row["cells"].values():
            covered |= set(range(c0, c0 + cs))
            box = (xb[c0], yb[r], xb[c0 + cs], yb[r + 1])
            abox = (bands[c0][0], yb[r], bands[c0 + cs - 1][1], yb[r + 1])
            cells.append(make_cell(words, r, c0, 1, cs, box, abox, pg, body))
        for c0 in set(range(k)) - covered:
            box = (xb[c0], yb[r], xb[c0 + 1], yb[r + 1])
            cells.append(make_cell([], r, c0, 1, 1, box, box, pg, body))
    at = {(c.r, c.c): c for c in cells if c.cs == 1 and c._tbox}
    xgap = []
    for i in range(k - 1):
        g = [at[(r, i + 1)]._tbox[0] - at[(r, i)]._tbox[2] for r in range(len(rows)) if (r, i) in at and (r, i + 1) in at]
        xgap.append(min(g) if g else bands[i + 1][0] - bands[i][1])
    ygap = [rows[i + 1]["top"] - rows[i]["bottom"] for i in range(len(rows) - 1)]
    return Raw(cells, False, xb, xgap, ygap, pg)


def paragraphs(lines, pg, body):
    paras = []
    for ln in lines:
        p = paras[-1] if paras else None
        h = ln["bottom"] - ln["top"]
        if p and 0 <= ln["top"] - p["bottom"] <= TOL["para_gap"] * h and abs(ln["size"] - p["size"]) < 0.5 \
                and ln["bold"] == p["bold"] and not kv_split(ln["text"]) and not kv_split(p["lines"][0]["text"]):
            p["lines"].append(ln)
            p["bottom"] = ln["bottom"]
        else:
            paras.append({"lines": [ln], "top": ln["top"], "bottom": ln["bottom"], "size": ln["size"], "bold": ln["bold"]})
    out = []
    for p in paras:
        words = [w for ln in p["lines"] for w in ln["words"]]
        text = " ".join(ln["text"] for ln in p["lines"])
        box = union(words)
        cf = char_feat(words, box, box, pg, body)
        tf = text_feat(text)
        feat = {**tf, **{k: cf[k] for k in ("bold", "italic", "size_ratio", "font", "color", "sup", "fill")},
                "kv": kv_split(text), "heading_rank": None}
        if any(struck(w, pg) for w in words):
            feat["struck"] = True
        out.append({"top": box[1], "bottom": box[3], "x0": box[0],
                    "item": Text(id="", text=text, feat=feat, prov={"page": pg["pno"], "bbox": r2(box)})})
    return out


def reading_order(items):
    """Top to bottom; items sharing a vertical band go left to right."""
    bands = []
    for it in sorted(items, key=lambda it: it["top"]):
        if bands and it["top"] < bands[-1]["bottom"] - 1:
            bands[-1]["items"].append(it)
            bands[-1]["bottom"] = max(bands[-1]["bottom"], it["bottom"])
        else:
            bands.append({"items": [it], "bottom": it["bottom"]})
    return [it["item"] for b in bands for it in sorted(b["items"], key=lambda it: it["x0"])]


def page_items(pg, body):
    tables, rest = ruled_tables(pg, body)
    btables, text_lines = borderless_tables(make_lines(rest), pg, body)
    items = [{"top": t.top, "bottom": t.bottom, "x0": t.x0, "item": t} for t in tables + btables]
    items += paragraphs(text_lines, pg, body)
    return reading_order(items)


# ---------------- step 5: stitching ----------------

def head(cells):
    return [(c.c, c.cs, " ".join(c.text.split())) for c in sorted(cells, key=lambda c: c.c) if c.r == 0]


def stitch(seq, doc):
    """seq: per-page item lists. Joins a table ending page n with one starting page n+1."""
    out = []
    for items in seq:
        if out and items and isinstance(out[-1], Raw) and isinstance(items[0], Raw):
            a, b = out[-1], items[0]
            if b.pno == a_last_page(a) + 1 and a.n_cols == b.n_cols and \
                    all(abs(x - y) <= TOL["col_match"] for x, y in zip(a.xb, b.xb)):
                join(a, b, doc)
                items = items[1:]
        out += items
    return out


def a_last_page(raw):
    return max(c.prov["page"] for c in raw.cells)


def join(a, b, doc):
    repeated = head(b.cells) == head(a.cells)
    score = 1.0 if repeated else TOL["cont_partial"]
    if repeated:
        for c in b.cells:
            if c.r == 0:
                doc.removed.append(Removed(c.text, c.prov["page"], c.prov["bbox"], "repeated_header"))
        b.cells = [c for c in b.cells if c.r != 0]
        for c in b.cells:
            c.r -= 1
        for c in a.cells:
            if c.r == 0:
                c.feat["repeat_hdr"] = True
        b_ygap = b.ygap[1:]
    else:
        b_ygap = b.ygap
    if not b.cells:
        return
    boundary = a.n_rows - 1
    dy = a.bottom - min(c._vbox[1] for c in b.cells)
    first = [c for c in b.cells if c.r == 0]
    last = [c for c in a.cells if c.r + c.rs == a.n_rows]
    key_empty = any(c.c == 0 and not c.text.strip() for c in first)
    if key_empty and any(c.text.strip() for c in first if c.c > 0):
        for c in first + last:
            c.flags.append("split_row")
    for c in b.cells:
        c.r += a.n_rows
        v = c._vbox
        c._vbox = (v[0], v[1] + dy, v[2], v[3] + dy)
    a.cells += b.cells
    a.cont[boundary] = score
    a.ygap = a.ygap + [0.0] + b_ygap
    a.xgap = [min(x, y) for x, y in zip(a.xgap, b.xgap)]
    a.notes.append(f"continues on page {b.pno} (continuation score {score})")
    a.n_rows = max(c.r + c.rs for c in a.cells)
    a.bottom = max(c._vbox[3] for c in a.cells)


# ---------------- entry points ----------------

def extract_pdf(path) -> Doc:
    doc = Doc(source=os.path.basename(path), format="pdf")
    try:
        pdf = pdfplumber.open(path)
        pages = pdf.pages
    except Exception as e:
        doc.refusals.append(Refusal("file", f"cannot open PDF (encrypted or damaged): {type(e).__name__}"))
        return doc
    with pdf:
        try:
            body = median([c["size"] for p in pages for c in p.chars if c.get("upright", True)], 10.0)
        except Exception as e:
            doc.refusals.append(Refusal("file", f"cannot read PDF content: {type(e).__name__}: {e}"))
            return doc
        ready = []
        for pno, page in enumerate(pages, 1):
            why = check_page(page)
            if why:
                doc.refusals.append(Refusal(f"page {pno}", why))
            else:
                ready.append(prepare(page, pno, body, doc))
        margin_noise(ready, doc)
        by_page = {pg["pno"]: pg for pg in ready}
        seq = stitch([page_items(pg, body) for pg in ready], doc)

        def rule_w(a, b, d):
            if a.prov["page"] != b.prov["page"]:
                return None
            pg, ab = by_page[a.prov["page"]], a.prov["bbox"]
            if d == "R":
                es = [e for e in pg["vedges"] if abs(e["x0"] - ab[2]) <= 1.5 and min(e["bottom"], ab[3]) > max(e["top"], ab[1])]
            else:
                es = [e for e in pg["hedges"] if abs(e["top"] - ab[3]) <= 1.5 and min(e["x1"], ab[2]) > max(e["x0"], ab[0])]
            return round(max(e.get("linewidth") or 0 for e in es), 2) if es else 0.0

        tcount, xcount = Counter(), Counter()
        for it in seq:
            if isinstance(it, Raw):
                n = tcount[it.pno]
                tcount[it.pno] += 1
                geo = {"ruled": it.ruled, "xgap": it.xgap, "ygap": it.ygap,
                       "cont": it.cont, "rule_w": rule_w}
                notes = it.notes + ([] if it.ruled else ["borderless"])
                doc.blocks += finalize(f"p{it.pno}-t{n}", it.cells, geo, notes)
            else:
                pno = it.prov["page"]
                it.id = f"p{pno}-x{xcount[pno]}"
                xcount[pno] += 1
                doc.blocks.append(it)
        sizes = sorted({round(b.feat["size_ratio"], 1) for b in doc.blocks
                        if b.kind == "text" and (b.feat.get("size_ratio") or 0) > 1.05}, reverse=True)
        for b in doc.blocks:
            if b.kind == "text" and (b.feat.get("size_ratio") or 0) > 1.05:
                b.feat["heading_rank"] = sizes.index(round(b.feat["size_ratio"], 1)) + 1
    return finish(doc, body)


def overlays(path, doc, resolution=100):
    """One PNG per page: cells (blue), text (grey), kept edges by conf (green/orange),
    pruned edges (red), removed noise (red box)."""
    cells = {c.id: c for b in doc.blocks if b.kind == "table" for c in b.cells}
    pngs = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            im = page.to_image(resolution=resolution)
            for c in cells.values():
                if c.prov.get("page") == pno:
                    im.draw_rect(c.prov["bbox"], fill=(40, 90, 255, 18), stroke=(40, 90, 255, 160), stroke_width=1)
            for b in doc.blocks:
                if b.kind == "text" and b.prov.get("page") == pno:
                    im.draw_rect(b.prov["bbox"], fill=(120, 120, 120, 25), stroke=(120, 120, 120, 160), stroke_width=1)
            for b in doc.blocks:
                if b.kind != "table":
                    continue
                for e, color in [(e, None) for e in b.edges] + [(e, (230, 30, 30, 230)) for e in b.pruned]:
                    s, t = cells.get(e.src), cells.get(e.dst)
                    if not s or not t or s.prov.get("page") != pno or t.prov.get("page") != pno:
                        continue
                    col = color or ((20, 160, 60, 220) if e.conf >= 0.9 else (240, 150, 0, 230))
                    p1 = ((s.prov["bbox"][0] + s.prov["bbox"][2]) / 2, (s.prov["bbox"][1] + s.prov["bbox"][3]) / 2)
                    p2 = ((t.prov["bbox"][0] + t.prov["bbox"][2]) / 2, (t.prov["bbox"][1] + t.prov["bbox"][3]) / 2)
                    im.draw_line([p1, p2], stroke=col, stroke_width=2)
            for r in doc.removed:
                if r.page == pno and r.bbox:
                    im.draw_rect(r.bbox, fill=(255, 0, 0, 30), stroke=(230, 30, 30, 220), stroke_width=2)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            pngs.append(buf.getvalue())
    return pngs
