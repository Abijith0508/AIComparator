"""Layer 1 output schema, calibration knobs and shared text features (see CLAUDE.md)."""
import json
import re
import statistics
from collections import Counter
from dataclasses import asdict, dataclass, field

# Calibration knobs. Tune on the real documents, never per-call.
TOL = dict(
    edge_min=0.5,         # edges whose rule/gap/page evidence is below this are pruned (jag/ratio never prune)
    borderless=0.85,      # `rule` component when no ruling line separates the cells
    jag_zero=0.5,         # an overhang of this fraction of the narrower cell scores jag 0 ...
    jag_pow=2,            # ... jag = 1 - (overhang/jag_zero)^jag_pow: 10% -> 0.96, 30% -> 0.64
    ratio_slope=1.0,      # small->big edge: ratio = 1 - ratio_slope * (span_ratio - 1): 1.25 -> 0.75, 1.5 -> 0.5, 2 -> 0
    gap_ok=2.0,           # gap component is 1.0 up to gap_ok * median gap ...
    gap_zero=4.0,         # ... falling linearly to 0 at gap_zero * median gap
    margin_frac=0.12,     # top/bottom band (fraction of page height) for header/footer
    repeat_frac=0.5,      # margin text on >= this fraction of pages is header/footer
    cid_frac=0.05,        # refuse a page with more broken glyphs than this
    image_page_frac=0.8,  # refuse a page if one image covers this much of it
    seg_gap_em=0.8,       # borderless: a gap wider than this * font size splits cells
    word_x=0.3,           # pdf word joining: x/y tolerance = this * median char size (pdfplumber: 3pt)
    word_y=0.3,
    snap=2.0,             # pt; clustering tolerance for grid lines
    col_match=3.0,        # pt; column boundaries must match within this to stitch pages
    cont_partial=0.7,     # continuation score when only column boundaries match
    para_gap=0.6,         # lines closer than this * line height join into a paragraph
    row_gap=2.5,          # borderless: max gap (x line height) between table rows
    wrap_gap=0.6,         # borderless: max gap (x line height) for a wrapped line
)


@dataclass
class Cell:
    id: str
    r: int
    c: int
    rs: int
    cs: int
    text: str
    conf: float = 1.0
    flags: list = field(default_factory=list)
    feat: dict = field(default_factory=dict)
    prov: dict = field(default_factory=dict)


@dataclass
class Edge:
    src: str
    dst: str
    dir: str  # 'R' | 'D'
    conf: float
    why: dict = field(default_factory=dict)
    feat: dict = field(default_factory=dict)


@dataclass
class Table:
    id: str
    n_rows: int
    n_cols: int
    cells: list
    edges: list
    pruned: list = field(default_factory=list)  # edges below edge_min, kept for debugging
    pages: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    ctx: dict = field(default_factory=dict)
    kind: str = "table"


@dataclass
class Text:
    id: str
    text: str
    feat: dict = field(default_factory=dict)
    prov: dict = field(default_factory=dict)
    kind: str = "text"


@dataclass
class Removed:
    text: str
    page: int | None
    bbox: list | None
    reason: str


@dataclass
class Refusal:
    where: str
    reason: str


@dataclass
class Doc:
    source: str
    format: str
    blocks: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    refusals: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)


def to_json(doc: Doc) -> str:
    return json.dumps(asdict(doc), sort_keys=True, indent=1, ensure_ascii=False)


# ---------- text features (observations only, never parsed values) ----------

NULLS = {"-", "–", "—", "--", "n/a", "na", "nil", "none", "null"}
_CUR = r"(?:[$€£₹¥]|usd|eur|inr|gbp|rs\.?)"
_NUM = r"[-+]?\d[\d,. ]*"
SHAPES = [
    ("date", r"\d{1,4}[./-]\d{1,2}[./-]\d{1,4}"),
    ("pct", _NUM + r"\s?%"),
    ("money", rf"{_CUR}\s?{_NUM}|{_NUM}\s?{_CUR}"),
    ("int", r"[-+]?\d{1,3}(?:[, ]\d{3})+|[-+]?\d+"),
    ("dec", r"[-+]?\d[\d,. ]*[.,]\d+"),
    ("code", r"(?=[^ ]*\d)(?=[^ ]*[a-z])[a-z0-9][a-z0-9\-_/.]*"),
]
ENUM = re.compile(r"^\s*(\(?(?:\d+(?:\.\d+)*|[a-z]|[ivx]+)[.)]|\d+(?:\.\d+)+)\s+(?=\S)", re.I)
KW = re.compile(r"\b(grand total|sub-?total|total|notes?|remarks|cont(?:inue)?d)\b", re.I)
KV = re.compile(r"^([^:\n]{1,40}):\s*\S")


def shape(t: str) -> str:
    s = " ".join(t.split()).lower()
    if not s:
        return "empty"
    if s in NULLS:
        return "null"
    for name, rx in SHAPES:
        if re.fullmatch(rx, s):
            return name
    return "text"


def text_feat(t: str) -> dict:
    m = ENUM.match(t)
    k = KW.search(t)
    return {
        "shape": shape(t),
        "enum": m.group(1) if m else None,
        "enum_depth": m.group(1).strip("().").count(".") + 1 if m else None,
        "kw": k.group(1).lower() if k else None,
        "colon": t.rstrip().endswith(":"),
        "caps": t.isupper() and any(ch.isalpha() for ch in t),
    }


def kv_split(t: str):
    m = KV.match(t)
    return m.end(1) if m else None


NUM_STYLES = {
    "1,234.56": re.compile(r"\b\d{1,3}(?:,\d{3})+\.\d+\b"),
    "1.234,56": re.compile(r"\b\d{1,3}(?:\.\d{3})+,\d+\b"),
    "1 234,56": re.compile(r"\b\d{1,3}(?: \d{3})+,\d+\b"),
}
DATE = re.compile(r"\b(\d{1,2})([./-])(\d{1,2})\2(\d{2,4})\b")


def doc_stats(texts: list[str], body_size) -> dict:
    num = Counter()
    dates = Counter()
    seps = Counter()
    for t in texts:
        for k, rx in NUM_STYLES.items():
            num[k] += len(rx.findall(t))
        for a, sep, b, _ in DATE.findall(t):
            seps[sep] += 1
            a, b = int(a), int(b)
            dates["DD/MM" if a > 12 else "MM/DD" if b > 12 else "ambiguous"] += 1
    return {
        "body_size": body_size,
        "num_style": dict(num),
        "date_style": {**dict(dates), "separators": dict(seps)},
    }


CAPTION = re.compile(r"^\s*(table|annexure|annex|schedule|appendix|exhibit)\s+[\w.]+", re.I)


def finish(doc: Doc, body_size) -> Doc:
    """Attach table context (text directly above/below) and document stats."""
    b = doc.blocks
    for i, blk in enumerate(b):
        if blk.kind != "table":
            continue
        above = b[i - 1] if i and b[i - 1].kind == "text" else None
        below = []
        for nxt in b[i + 1:i + 4]:
            if nxt.kind != "text":
                break
            below.append(nxt.id)
        blk.ctx = {
            "above": above.id if above else None,
            "below": below,
            "caption_match": bool(above and CAPTION.match(above.text)),
        }
    texts = [x.text for x in b if x.kind == "text"]
    texts += [c.text for x in b if x.kind == "table" for c in x.cells]
    doc.stats = doc_stats(texts, body_size)
    # font_differs: the item's font is not the body font (the one carrying the most text).
    # Style evidence that survives font names without "Bold" (e.g. CIDFont+F1 vs +F2).
    items = [x for x in b if x.kind == "text"] + [c for x in b if x.kind == "table" for c in x.cells]
    fonts = Counter()
    for x in items:
        if x.feat.get("font"):
            fonts[x.feat["font"]] += len(x.text.strip())
    body_font = fonts.most_common(1)[0][0] if fonts else None
    doc.stats["body_font"] = body_font
    for x in items:
        f = x.feat.get("font")
        x.feat["font_differs"] = None if f is None or body_font is None else f != body_font
    return doc


def median(xs, default=0.0):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else default
