"""Step 4: directed RIGHT/DOWN edges with confidence, tiling pruning, split into blocks.

Both flows end in a grid of cells (r, c, rs, cs). Candidate edges come from grid
adjacency; for PDF their confidence comes from geometry (`geo`), for docx it is 1.0.
"""
from .model import TOL, Edge, Table, Text, median


def occupancy(cells):
    at = {}
    for x in cells:
        for r in range(x.r, x.r + x.rs):
            for c in range(x.c, x.c + x.cs):
                at[(r, c)] = x
    return at


def _uniq(xs):
    out = []
    for x in xs:
        if x is not None and all(x is not y for y in out):
            out.append(x)
    return out


def neighbours(cell, at, d, reverse=False):
    """Cells directly RIGHT ('R') or DOWN ('D') of `cell`; LEFT / UP when reverse."""
    if d == "R":
        c = cell.c - 1 if reverse else cell.c + cell.cs
        return _uniq(at.get((r, c)) for r in range(cell.r, cell.r + cell.rs))
    r = cell.r - 1 if reverse else cell.r + cell.rs
    return _uniq(at.get((r, c)) for c in range(cell.c, cell.c + cell.cs))


def tiles_err(span, parts):
    """Worst seam error when `parts` should cover `span` edge to edge."""
    if not parts:
        return float("inf")
    parts = sorted(parts)
    errs = [abs(parts[0][0] - span[0]), abs(parts[-1][1] - span[1])]
    errs += [abs(a[1] - b[0]) for a, b in zip(parts, parts[1:])]
    return max(errs)


def curve(o):
    """Fraction of misfit -> score: a few points for small misfits, 0 at jag_zero."""
    return max(0.0, 1 - (min(o, 1.0) / TOL["jag_zero"]) ** TOL["jag_pow"])


def jag(sa, sb):
    """How cleanly two spans join: the part of the narrower span lying outside the other,
    as a fraction of it, mapped to a score. Small overhangs cost a few points; it falls
    sharply towards jag_zero (default 50%) and is 0 beyond. Overhang under `snap` pt is jitter."""
    n, w = sorted((sa, sb), key=lambda s: s[1] - s[0])
    out = max(0.0, w[0] - n[0]) + max(0.0, n[1] - w[1])
    return curve(0.0 if out < TOL["snap"] else out / max(n[1] - n[0], 1e-6))


def wide_side(a, b, span, at, d):
    """How well the wider cell's neighbours (on the side facing the other cell) tile its
    span, scored on the same curve. Catches a small cell under a much wider one whose
    other neighbours do not line up with its edges."""
    wa, wb = span(a), span(b)
    if (wa[1] - wa[0]) >= (wb[1] - wb[0]):
        w, parts = wa, [span(p) for p in neighbours(a, at, d)]
    else:
        w, parts = wb, [span(p) for p in neighbours(b, at, d, reverse=True)]
    err = tiles_err(w, parts)
    return curve(0.0 if err < TOL["snap"] else err / max(w[1] - w[0], 1e-6))


def size_score(la, lb):
    """Edge from a smaller cell (extent la) to a bigger one (lb): falls linearly with the
    ratio, 0 at 1 + 1/ratio_slope. A big cell linking to smaller ones (a spanning header
    over its sub-columns) scores 1.0."""
    if la >= lb:
        return 1.0
    return round(max(0.0, 1 - TOL["ratio_slope"] * (lb / max(la, 1e-6) - 1)), 3)


def _score(a, b, d, at, geo):
    """Confidence components for PDF edge a->b. conf = min(components)."""
    if d == "R":
        span = lambda x: (x._vbox[1], x._vbox[3])
        k, gaps = a.c + a.cs - 1, geo["xgap"]
    else:
        span = lambda x: (x._vbox[0], x._vbox[2])
        k, gaps = a.r + a.rs - 1, geo["ygap"]
    g = gaps[k] if k < len(gaps) and gaps[k] is not None else 0.0
    med = max(median([x for x in gaps if x is not None and x >= 0]), 1.0)
    lo, hi = TOL["gap_ok"] * med, TOL["gap_zero"] * med
    gap = 1.0 if g <= lo else max(0.0, (hi - g) / (hi - lo))
    page = geo["cont"].get(k, 1.0) if a.prov.get("page") != b.prov.get("page") else 1.0
    why = {
        "jag": min(jag(span(a), span(b)), wide_side(a, b, span, at, d)),
        "rule": 1.0 if geo["ruled"] else TOL["borderless"],
        "gap": gap,
        "page": page,
    }
    la, lb = span(a)[1] - span(a)[0], span(b)[1] - span(b)[0]
    why["ratio"] = size_score(la, lb) if abs(la - lb) >= TOL["snap"] else 1.0
    return {n: round(v, 3) for n, v in why.items()}, g, round(max(la, lb) / max(min(la, lb), 1e-6), 2)


STYLE = ("bold", "size_ratio", "font")


def edge_feat(a, b, fwd, back, gap, rule_w, ratio):
    fa, fb = a.feat, b.feat
    return {
        # fill None means "no fill observed", so it is compared as-is.
        "style_change": fa.get("fill") != fb.get("fill") or any(
            fa.get(k) is not None and fb.get(k) is not None and fa[k] != fb[k] for k in STYLE
        ),
        "shape_change": fa.get("shape") != fb.get("shape"),
        "gap_pt": None if gap is None else round(gap, 2),
        "rule_w": rule_w,
        "crosses_page": a.prov.get("page") != b.prov.get("page"),
        "fan": "fan-out" if len(fwd) > 1 else "fan-in" if len(back) > 1 else "1:1",
        "span_ratio": ratio,  # wider / narrower extent along the shared side (1.0 = same size)
    }


def finalize(tid, cells, geo=None, notes=None):
    """Grid cells -> blocks. Returns Tables (one per connected component of kept
    edges) and Text blocks (single non-empty cells left on their own)."""
    at = occupancy(cells)
    kept, pruned = [], []
    for a in cells:
        for d in "RD":
            fwd = neighbours(a, at, d)
            for b in fwd:
                if geo is None:
                    ext = (lambda x: x.rs) if d == "R" else (lambda x: x.cs)  # grid units
                    ratio = round(max(ext(a), ext(b)) / min(ext(a), ext(b)), 2)
                    why, g, rw = {"source": "docx_grid", "ratio": size_score(ext(a), ext(b))}, None, None
                    conf = why["ratio"]
                else:
                    why, g, ratio = _score(a, b, d, at, geo)
                    conf, rw = min(why.values()), geo["rule_w"](a, b, d)
                feat = edge_feat(a, b, fwd, neighbours(b, at, d, reverse=True), g, rw, ratio)
                # jaggedness and size ratio only lower conf (L2 weighs them); hard evidence (rule, gap, page) cuts
                hard = min((v for k, v in why.items() if k not in ("jag", "ratio") and isinstance(v, float)), default=1.0)
                (kept if hard >= TOL["edge_min"] else pruned).append((a, b, d, round(conf, 3), why, feat))

    parent = {id(c): id(c) for c in cells}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, *_ in kept:
        parent[find(id(a))] = find(id(b))
    groups = {}
    for c in cells:
        groups.setdefault(find(id(c)), []).append(c)
    comps = sorted(groups.values(), key=lambda g: min((c.r, c.c) for c in g))
    multi = [g for g in comps if len(g) > 1]
    owner = {id(c): n for n, g in enumerate(comps) if len(g) > 1 for c in g}

    # pass 1: compact each component's grid and give every cell its final id, so that
    # edges between components (pruned) reference real ids
    names = {}
    for n, g in enumerate(comps):
        if len(g) == 1:
            g[0].id = f"{tid}-x{g[0].r}c{g[0].c}"
            continue
        name = names[n] = f"{tid}-{n}" if len(multi) > 1 else tid
        rows = sorted({r for c in g for r in range(c.r, c.r + c.rs)})
        cols = sorted({k for c in g for k in range(c.c, c.c + c.cs)})
        rmap = {r: i for i, r in enumerate(rows)}
        cmap = {k: i for i, k in enumerate(cols)}
        for c in g:
            r1, c1 = rmap[c.r + c.rs - 1], cmap[c.c + c.cs - 1]
            c.r, c.c = rmap[c.r], cmap[c.c]
            c.rs, c.cs = r1 - c.r + 1, c1 - c.c + 1
            c.id = f"{name}-r{c.r}c{c.c}"

    blocks = []
    for n, g in enumerate(comps):
        if len(g) == 1:
            c = g[0]
            if c.text.strip():  # an empty lone cell carries nothing
                blocks.append(Text(id=c.id, text=c.text,
                                   feat={**c.feat, "from_table": tid, "flags": c.flags}, prov=c.prov))
            continue
        ids = {id(c) for c in g}
        edges = [Edge(a.id, b.id, d, conf, why, feat) for a, b, d, conf, why, feat in kept if id(a) in ids]
        # a pruned edge is shown with its source's table, or its target's if the source is not in a table
        lost = [Edge(a.id, b.id, d, conf, why, feat) for a, b, d, conf, why, feat in pruned
                if owner.get(id(a), owner.get(id(b))) == n]
        for c in g:
            confs = [e[3] for e in kept if e[0] is c or e[1] is c]
            c.conf = min(confs) if confs else 0.0
        g.sort(key=lambda c: (c.r, c.c))
        t_notes = list(notes or [])
        if len(multi) > 1:
            t_notes.append(f"{tid} split into {len(multi)} tables by pruned edges")
        pages = sorted({c.prov["page"] for c in g if c.prov.get("page") is not None})
        blocks.append(Table(id=names[n], n_rows=max(c.r + c.rs for c in g), n_cols=max(c.c + c.cs for c in g),
                            cells=g, edges=edges, pruned=lost, pages=pages, notes=t_notes))
    return blocks
