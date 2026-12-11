"""Layer 1 checks. The docx is the ground truth for the PDF flow (see CLAUDE.md)."""
import os

import pytest

import make_fixtures

from layer1 import extract
from layer1.edges import finalize, jag, size_score
from layer1.model import Cell, to_json


def get(fx, name):
    return extract(os.path.join(fx, name))


def norm(t):
    return " ".join(t.split())


def tables(doc):
    return [(t.n_rows, t.n_cols, sorted((c.r, c.c, c.rs, c.cs, norm(c.text)) for c in t.cells))
            for t in doc.blocks if t.kind == "table"]


def text_stream(doc):
    return norm(" ".join(b.text for b in doc.blocks if b.kind == "text"))


# ---------- docx is the ground truth for the PDF flow ----------

@pytest.mark.parametrize("name", ["basic", "long", "borderless"])
def test_pdf_tables_equal_docx(fx, name):
    d, p = get(fx, name + ".docx"), get(fx, name + ".pdf")
    assert not d.refusals and not p.refusals
    assert tables(p) == tables(d)


@pytest.mark.parametrize("name", ["basic", "long", "borderless"])
def test_pdf_text_equals_docx(fx, name):
    d, p = get(fx, name + ".docx"), get(fx, name + ".pdf")
    pt = text_stream(p)
    if len({r.page for r in p.removed}) <= 1:  # single page: running header can't be learnt, kept as text
        pt = norm(pt.replace(make_fixtures.COMPANY, ""))
    assert pt == text_stream(d)


def test_noise_removed_and_logged(fx):
    p = get(fx, "long.pdf")
    reasons = {(r.reason, norm(r.text)) for r in p.removed}
    assert ("header", make_fixtures.COMPANY) in reasons
    assert {("page_no", f"Page {i} of 3") for i in (1, 2, 3)} <= reasons
    assert sum(r.reason == "image" for r in p.removed) == 3
    assert sum(r.reason == "repeated_header" for r in p.removed) == 8  # 4 cells x pages 2, 3
    everything = " ".join([b.text for b in p.blocks if b.kind == "text"] +
                          [c.text for b in p.blocks if b.kind == "table" for c in b.cells])
    assert make_fixtures.COMPANY not in everything and "Page 1 of" not in everything


def test_stitched_table_spans_pages(fx):
    t = [b for b in get(fx, "long.pdf").blocks if b.kind == "table"]
    assert len(t) == 1 and t[0].pages == [1, 2, 3] and t[0].n_rows == 121
    cross = [e for e in t[0].edges if e.feat["crosses_page"]]
    assert cross and all(e.why["page"] == 1.0 for e in cross)


# ---------- features ----------

def cells_by_text(doc):
    return {norm(c.text): c for b in doc.blocks if b.kind == "table" for c in b.cells}


@pytest.mark.parametrize("ext", ["docx", "pdf"])
def test_features(fx, ext):
    c = cells_by_text(get(fx, "basic." + ext))
    assert c["Item Code"].feat["fill"] == "D9D9D9" and c["Item Code"].feat["bold"] is True
    assert c["Rate1"].feat["sup"] is True
    assert c["12,500.00"].feat["align"] == "R" and c["12,500.00"].feat["shape"] == "dec"
    assert "struck" in c["2.00"].flags
    assert c["Fasteners"].rs == 2 and c["Weight (kg)"].cs == 2
    assert cells_by_text(get(fx, "long." + ext))["Line"].feat["repeat_hdr"] is True


def test_edge_features_mark_header_boundary(fx):
    p = get(fx, "basic.pdf")
    t = next(b for b in p.blocks if b.kind == "table")
    e = next(e for e in t.edges if e.src.endswith("r0c2") and e.dir == "D")
    assert e.feat["style_change"] and e.feat["shape_change"]


# ---------- edge confidence ----------

def test_edge_confidence_ruled_vs_borderless(fx):
    ruled = next(b for b in get(fx, "basic.pdf").blocks if b.kind == "table")
    assert all(e.conf >= 0.9 for e in ruled.edges)
    loose = next(b for b in get(fx, "borderless.pdf").blocks if b.kind == "table")
    assert loose.edges and all(e.conf <= 0.85 for e in loose.edges)
    docx = [e for b in get(fx, "basic.docx").blocks if b.kind == "table" for e in b.edges]
    assert all(e.conf == e.why["ratio"] for e in docx)  # exact grid: only the size ratio lowers conf
    assert any(e.conf < 1.0 for e in docx) and all(e.conf == 1.0 for e in docx if e.feat["span_ratio"] == 1.0)


def box_cell(r, c, rs, cs, box):
    cell = Cell(id="", r=r, c=c, rs=rs, cs=cs, text=f"{r}{c}", prov={"page": 1, "bbox": list(box)})
    cell._vbox = box
    return cell


GEO = dict(tol=2.5, ruled=True, xgap=[0.0], ygap=[0.0, 0.0], cont={}, rule_w=lambda a, b, d: None)


def test_clean_join_keeps_spanning_cell():
    # A spans B + C exactly.
    a = box_cell(0, 0, 2, 1, (0, 0, 50, 40))
    b = box_cell(0, 1, 1, 1, (50, 0, 100, 20))
    c = box_cell(1, 1, 1, 1, (50, 20, 100, 40))
    (t,) = finalize("t", [a, b, c], GEO)
    assert not t.pruned and {(e.src, e.dst) for e in t.edges if e.dir == "R"} == {("t-r0c0", "t-r0c1"), ("t-r0c0", "t-r1c1")}


def test_staggered_three_boxes_lower_conf_but_stay_joined():
    # A ends halfway down C: A->C overhangs C by 50% (jag 0); A->B is contained, but A's
    # neighbours miss A's bottom edge by 1/3 of A (wide-side check: 0.56). Jaggedness only
    # lowers conf (L2 weighs it); it never cuts the table.
    a = box_cell(0, 0, 2, 1, (0, 0, 50, 30))
    b = box_cell(0, 1, 1, 1, (50, 0, 100, 20))
    c = box_cell(1, 1, 2, 1, (50, 20, 100, 40))
    blocks = finalize("t", [a, b, c], dict(GEO, ygap=[0.0, 0.0, 0.0]))
    assert [blk.kind for blk in blocks] == ["table"]
    (t,) = blocks
    r = {e.dst: e for e in t.edges if e.dir == "R"}
    assert not t.pruned and r["t-r0c1"].why["jag"] == 0.556 and r["t-r1c1"].conf == 0.0
    assert r["t-r0c1"].feat["span_ratio"] == 1.5


def test_wide_gutter_splits_side_by_side_tables():
    cells = [box_cell(r, c, 1, 1, (c * 60, r * 20, c * 60 + 50, r * 20 + 20)) for r in range(3) for c in range(4)]
    blocks = finalize("t", cells, dict(GEO, ruled=False, xgap=[10.0, 80.0, 10.0], ygap=[2.0, 2.0]))
    assert [b.kind for b in blocks] == ["table", "table"] and [b.n_cols for b in blocks] == [2, 2]


def test_jag_curve():
    assert jag((0, 100), (0, 100)) == 1.0
    assert jag((0, 100), (1, 101)) == 1.0  # under `snap`: jitter
    assert round(jag((0, 100), (10, 110)), 2) == 0.96
    assert round(jag((0, 100), (30, 130)), 2) == 0.64
    assert jag((0, 100), (50, 150)) == 0.0
    assert jag((0, 40), (0, 20)) == 1.0  # contained; the wide side is checked by wide_side()


def test_wide_cell_over_cells_that_tile_it_stays_clean():
    a = box_cell(0, 0, 1, 2, (0, 0, 100, 20))  # "Weight (kg)" over Net | Gross
    b = box_cell(1, 0, 1, 1, (0, 20, 50, 40))
    c = box_cell(1, 1, 1, 1, (50, 20, 100, 40))
    (t,) = finalize("t", [a, b, c], dict(GEO, xgap=[0.0], ygap=[0.0]))
    d = [e for e in t.edges if e.dir == "D"]
    assert len(d) == 2 and all(e.conf == 1.0 and e.feat["span_ratio"] == 2.0 for e in d)


def test_small_to_big_link_drops_linearly_with_the_ratio():
    assert [size_score(1, r) for r in (1, 1.25, 1.5, 2, 3)] == [1.0, 0.75, 0.5, 0.0, 0.0]
    assert size_score(2, 1) == 1.0  # big -> small (a spanning header over sub-columns) is not penalised
    a = box_cell(0, 0, 1, 1, (0, 0, 50, 20))   # a key cell ...
    b = box_cell(0, 1, 2, 1, (50, 0, 100, 30))  # ... linked to a value 1.5x its height
    c = box_cell(1, 0, 1, 1, (0, 20, 50, 30))
    (t,) = finalize("t", [a, b, c], dict(GEO, xgap=[0.0], ygap=[0.0]))
    r = {e.src: e for e in t.edges if e.dir == "R"}
    assert r["t-r0c0"].why["ratio"] == 0.5 and not t.pruned  # lowers conf, never prunes


# ---------- refusals and determinism ----------

def test_refusals(fx):
    assert get(fx, "tracked.docx").refusals[0].where == "document"
    assert "no text layer" in get(fx, "image_only.pdf").refusals[0].reason
    enc = os.path.join(fx, "enc", "encrypted.pdf")
    if os.path.exists(enc):
        assert extract(enc).refusals[0].where == "file"
    odd = os.path.join(fx, "logo.png")
    assert extract(odd).refusals[0].where == "file"


def test_deterministic(fx):
    for name in ("basic.pdf", "basic.docx"):
        assert to_json(get(fx, name)) == to_json(get(fx, name))


def test_doc_stats(fx):
    s = get(fx, "basic.pdf").stats
    assert s["num_style"]["1,234.56"] >= 3 and s["date_style"]["DD/MM"] == 1


