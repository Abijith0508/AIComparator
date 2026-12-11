# AI_Comparator: CLAUDE.md (v1, 2026-12-09)

## What this is
A local tool that takes table-heavy documents and **compares their values**. The tables have no fixed layout or header names, so the tool has to:
- work out what each header means
- find the section headers
- line up rows across documents
- alert the user to value mismatches

**False positives are intolerable.** A wrong "mismatch" alert is worse than a missed one.

## Hard constraints
- **Local only.** No document data leaves the machine: no hosted or free-tier AI APIs. If a model is ever needed, it is local (Ollama), at temperature 0, with a pinned version and answers cached by input hash.
- **Python backend.**
- **Inputs: .docx and digital PDF only.** Scanned PDFs and images are out of scope: no OCR.
- Comparison: initially **three known document types**, compared against each other. The comparison topology is still open (see "Open questions").

## Core principles (apply in every layer)
1. **Abstain by default.** The verdicts are `MATCH`, `MISMATCH` (the only alert), `UNVERIFIED`, `ONLY_IN_A` and `ONLY_IN_B`. Any doubt gives `UNVERIFIED`.
2. **No layer trusts the previous one.** Confidence is carried through every layer.
3. **Values are verbatim.** Copy text from the source exactly. No model or step may rewrite, "fix" or reformat a value; normalization happens only at compare time.
4. **Refuse, don't guess.** If a page or table can't be read reliably, refuse it with a reason. Never drop anything silently: every removal is logged.
5. **No fuzzy matching** for headers or row keys. Normalize, then match exactly. An unmatched item is reported, not guessed.
6. **Determinism.** The same input always gives the same output: stable IDs and sorted output.

## Pipeline
```
docx ──► docx_in ────────────────────────────────────────────┐
                                                             ├─► Doc objects ─► L2 label ─► field map ─► L3 compare ─► L4 UI
pdf ───► words+lines ─► noise ─► cells ─► edges+conf ─► stitch ┘
```
| Layer | Job | Status |
|---|---|---|
| L1 | File → structured `Doc` objects (tables + text, noise removed, edge confidence) | **built** (v1; see "Layer 1 as built") |
| L2 | Interpret the input matrices: key-value pairs (left→right or top→bottom) and tables (a key-value pattern that repeats, down or across) | **redesign from scratch** (v3 removed 2026-12-11; only the master key list remains) |
| L2.5 | Map verbatim labels to canonical keys (type is chosen by the user: PO / SI / PSS) | planned |
| Map | Map raw headers → canonical fields via a config of known columns | planned |
| L3 | Join rows, normalize, apply the mismatch gate | planned |
| L4 | UI: MISMATCH and UNVERIFIED lists, with evidence from both documents | planned |

---

## Layer 1 spec (current work)

Two input flows produce **one output schema**:
- **docx → objects directly.** The grid is exact, so every edge has conf 1.0 and no graph is built.
- **PDF → words + ruling lines → noise removal → cells → directed RIGHT/DOWN edges with confidence (jaggedness lowers it) → page stitching → objects.**

L1 **labels nothing**; it only records features (bold, size_ratio, …) for L2.

### Output schema (`backend/layer1/model.py`, dataclasses → JSON)
```python
Doc:     source, format, blocks: list[Text | Table], removed: list[Removed], refusals: list[Refusal], stats
Text:    id, text, feat, prov                         # text between tables, in reading order
Table:   id, n_rows, n_cols, cells, edges, pages, notes, ctx
Cell:    id, r, c, rs, cs, text, conf, flags, feat, prov
Edge:    src, dst, dir ('R'|'D'), conf, why: {component: score}, feat
Removed: text, page, bbox, reason                     # footer, page_no, letterhead, watermark, image, repeated_header…
Refusal: where, reason
prov:    {page, bbox} for PDF  |  {table_idx, row, col} for docx
```
(`feat`, `ctx` and `stats` are defined under "Features for L2" below.)
- **Reading order:** blocks go top to bottom; blocks sharing a vertical band (side by side) go left to right. Text between tables becomes `Text` blocks in place.
- **Cell `conf`** = the minimum conf of its kept edges. A cell left with no kept edges is not a table cell: it becomes a `Text` block with `feat.from_table` (empty ones are dropped).
- **Stable IDs:** `p{page}-t{n}-r{r}c{c}` for cells, `p{page}-x{n}` for text blocks.
- **Cell flags:** `had_image`, `field` (a formula field, never MISMATCH), `split_row`, `struck` (strikethrough, never compared), `comment` (a docx reviewer comment).

### Features for L2 (observations only: no labels, no parsed values)
Stored as `Cell.feat`, `Edge.feat`, `Table.ctx`, `Text.feat`, `Doc.stats`. Every feature is optional: if one can't be read reliably, it is `None`, never a guess.

**Cell features (`Cell.feat`)**

| Key | Meaning | docx source | PDF source | Helps L2 decide |
|---|---|---|---|---|
| `shape` | int / dec / pct / money / date / code / text / empty / null-token (`-`, `—`, `N/A`, `nil`) | regex on the text | regex on the text | A text cell over a numeric column is a header; an explicit null is different from blank |
| `fill` | background colour, or None | `w:shd` on the cell | filled rect under the cell box | Shaded rows are usually headers (**strong**) |
| `align` | L / C / R | `w:jc` | text position inside the cell box | R → value, C → header |
| `bold`, `italic` | bool | run `rPr` | font name contains Bold / Italic | header vs value |
| `size_ratio` | font size / `Doc.stats.body_size` | run `sz` | char size | heading level |
| `font`, `color` | font name, RGB | run `rFonts`, `color` | char `fontname`, `non_stroking_color` | a header font differs from the body font |
| `indent` | left offset in pt | `w:ind` | x offset inside the first-column cell | row-header hierarchy (sub-items) |
| `enum`, `enum_depth` | a leading "1." / "2.3" / "a)" / "(i)", and its depth | text + `w:numPr` (`ilvl`, `numId`) | text | section depth; a 1, 2, 3 run marks a row-key column |
| `kw` | total / subtotal / grand total / note / remarks / contd | lexicon on the text | lexicon on the text | total rows, continuation rows |
| `colon`, `caps` | trailing ":"; all caps | text, `w:caps` | text | key/value pairs, section titles |
| `repeat_hdr` | the row is marked or observed as a repeated header | `w:tblHeader` on the row | row text repeated after a page break | almost certainly a header row (**strong**) |
| `style` | style name / outline level | paragraph style, `w:outlineLvl` | — | headings, for free |
| `border_bottom_w` | width of the bottom border | `w:tcBorders` | width of the line under the cell | end of the header block |
| `sup` | contains a superscript / footnote marker | `vertAlign=superscript` | smaller, raised chars | links the cell to a note below the table |

Cell flags (safety): `struck` (strikethrough: `w:strike` / `w:dstrike`, or a line through the text in a PDF → **never compared**), `comment` (a docx `w:commentReference`), `had_image`, `field`, `split_row`.

**Edge features (`Edge.feat`)**

| Key | Meaning | Helps L2 decide |
|---|---|---|
| `style_change` | bold / size / fill / font differs across the edge | header→value boundary (**strongest single signal**) |
| `shape_change` | e.g. text → number | header→value boundary, from content |
| `gap_pt` | raw gap in points | also an input to conf |
| `rule_w` | width of the ruling line between the cells (0 if none) | a thick rule under the header |
| `crosses_page` | bool | treat with care; also an input to conf |
| `fan` | 1:1 / fan-out / fan-in | fan-out = spanning, multi-level header |

**Table context (`Table.ctx`)**
- `above`: id of the Text block directly above (within one gap), a candidate title or section.
- `below`: ids of the Text blocks directly below, candidate notes and footnotes ("* excl. VAT").
- `caption_match`: matches "Table 3", "Annexure A", "Schedule B" in `above`.

**Text block features (`Text.feat`)**
- `kv`: split position of a "Key: Value" line (e.g. `Invoice No: 123`), for document-level fields such as PO number and date.
- `heading_rank`: size rank, or docx outline level.
- `enum`, `bold`, `size_ratio`, `caps`, `colon`: as for cells.

**Document stats (`Doc.stats`)**
- `body_size`: median body font size, the base for `size_ratio`.
- `num_style`: counts of `1,234.56` vs `1.234,56` vs `1 234,56` patterns.
- `date_style`: evidence for DD/MM vs MM/DD (any day > 12 settles it), and the separators seen.
- L3 uses these to resolve otherwise-ambiguous parses instead of returning UNVERIFIED.

**Priority if time is short:** `fill`, `align`, `style_change`, `shape`, `repeat_hdr` (these settle most header/value decisions without an LLM), plus the `struck` flag, which is mandatory: a struck-out value that gets compared is a guaranteed false positive.

**Not in L1:** row/column profiles (fraction numeric per column), column uniqueness (row-key candidates), arithmetic checks (total rows, qty × rate = amount), parsed or normalized values. L2's first pass computes these from the features above; L1 records only what is on the page.

**Tests for features:** the docx fixtures set shading, alignment, bold, strikethrough, a repeated header row and a footnote superscript. Assert that each appears in the docx output, and in the PDF output where it can be observed from the PDF (`fill`, `align`, `bold`, `struck`, `repeat_hdr`, `sup`).

### Step 1: intake and refusal
- Detect the format from magic bytes: `%PDF` → PDF; a zip containing `word/document.xml` → docx. Anything else is refused.
- **PDF:** refuse encrypted files. Refuse a page if:
  - it has no characters
  - more than ~5% of its characters are `(cid:N)` or `�` (a broken font mapping)
  - it is mostly one image (a disguised scan)
- **docx:** refuse files with tracked changes (`w:ins` / `w:del`); they must be accepted first. Refuse tables whose cells are hidden inside content controls (`w:sdt` in `w:tr`). Ragged rows and nested tables are read (see "Layer 1 as built").

### Step 2: noise removal (every item is logged in `Removed`)
| Noise | docx | PDF |
|---|---|---|
| Page header/footer, company name, letterhead | Not read: these live in header/footer parts outside the body | Margin-band text repeated on ≥ 50% of pages at the same position, compared with digits masked |
| Page numbers | Not in the body | Margin text matching `^(page\s*)?\d+(\s*(of\|/)\s*\d+)?$` |
| Page breaks | `w:br type=page` and `lastRenderedPageBreak` ignored; an author-split table is joined (step 5) | Pages stitched (step 5) |
| Images (logo, signature, stamp) | Inline shapes dropped; a cell that held one gets the flag `had_image` | Dropped; a cell whose box overlaps one gets the flag `had_image` |
| Watermarks | Sit in the header part, so they are skipped | Non-upright or rotated characters; very large light-grey text |
| Other artifacts | Hidden text (`w:vanish`) dropped; text boxes (`w:txbxContent`) skipped with a warning | `dedupe_chars()`; invisible text (white, outside the cropbox, size < 1); decorative lines that bound no cell |

A single-page PDF has no repetition to learn from, so margin text that isn't a page number is **kept as `Text`**, never put in a table. Noise left outside tables is harmless; deleting data is not.

### Step 3: cells
- **docx:**
  - Walk `doc.iter_inner_content()`.
  - Resolve `gridSpan` / `vMerge` through `cell._tc` identity (python-docx repeats merged cells), so each merged cell becomes one cell with `rs` / `cs`.
  - Cell text is verbatim, paragraphs joined with `\n`.
  - Rebuild auto-numbering (`paragraph.text` omits it, and it is often the row key).
  - Flag `w:fldSimple` / `w:instrText` cells as `field`.
- **PDF, ruled tables:** cell boxes come from pdfplumber `page.find_tables()` (lines strategy). Reuse it; don't reimplement it.
- **PDF, borderless tables:**
  - Words → lines (shared baseline) → row bands (gaps in the y-projection) → cells (horizontal gaps > k × space width).
  - Wrapped lines inside one band become one cell.
  - A run of ≥ 2 bands with ≥ 2 aligned cells is a table; everything else is `Text`.

### Step 4: directed edges with confidence
- Only **RIGHT and DOWN** edges exist, because values sit to the right of or below their field. The graph is acyclic; walk backwards via predecessors.
- **docx:** RIGHT goes to the next column and DOWN to the next row; spanning cells get several edges. `conf = 1.0`, `why = {"source": "docx_grid"}`.
- **PDF:** a candidate edge goes to the nearest cell whose span overlaps. An edge never crosses a ruling line.
- **Jaggedness lowers confidence; it never cuts an edge** (user decision, 2026-12-10). L2 weighs each direction separately, so a weak RIGHT link does not cost a strong DOWN link.
  - Overhang = the part of the narrower cell's span lying outside the other's, as a fraction of it (heights for R edges, widths for D edges). Under `TOL.snap` (2pt) it is jitter and counts as 0.
  - `jag = 1 − (overhang / TOL.jag_zero)^TOL.jag_pow` (0.5, 2): 5% → 0.99, 10% → 0.96, 20% → 0.84, 30% → 0.64, 40% → 0.36, ≥ 50% → 0. (The 3-box case: A spans B + C exactly, so both joins score 1; if A ends halfway down C, A→C scores 0 and A→B stays 1.)
  - The wider cell is also checked from its own side: its neighbours facing the other cell must tile its span; the tiling error goes through the same curve. `jag = min(pair overhang, wide-side tiling)`, so a wide cell over cells that tile it stays 1.0, and one that only half-covers drops. `Edge.feat.span_ratio` = wider span / narrower span (grid units for docx).
  - **Size ratio** (user decision, 2026-12-10): an edge from a smaller cell to a bigger one (extent along the shared side, more than `snap` apart) gets `ratio = 1 − TOL.ratio_slope × (span_ratio − 1)` (slope 1.0): 1.25× → 0.75, 1.5× → 0.5, ≥ 2× → 0. A bigger cell linking to smaller ones (a spanning header over its sub-columns, a vMerged group over its rows) scores 1.0. It applies to docx too (grid units), so docx conf is 1.0 except on small→big edges. Like `jag`, it lowers conf and never prunes.
  - Measure it on **cell boxes / row bands, never raw text boxes**: vertically centred text in a wrapped row would otherwise look jagged.
- **`conf = min(components)`.** The weakest piece of evidence decides; every component is logged in `why`:

| Component | Score |
|---|---|
| `jag` | the overhang curve above; never prunes |
| `ratio` | small→big size ratio (above); never prunes |
| `rule` | 1.0 if a shared ruling border separates the cells; `TOL.borderless` (0.85) if not |
| `gap` | 1.0 up to 2 × the block's median gap, falling linearly to 0 at 4 × |
| `page` | 1.0 on the same page; across a page break, the continuation score from step 5 |

- Edges whose hard evidence (`rule`, `gap`, `page`) is below `TOL.edge_min` (0.5) are dropped from the output but drawn in the overlay. A kept edge can still have a low `conf` because of `jag`. Blocks are the connected components of the kept edges (a small union-find; no networkx).
- Pruned edges often mark **block boundaries**, such as side-by-side tables.

### Step 5: page stitching
- **PDF:**
  - Stack the pages into one coordinate space.
  - The first table on page n+1 continues the last table on page n if their column boundaries match within tol.
  - Continuation score: 1.0 if the header repeats and the boundaries match; 0.7 if only the boundaries match.
  - A repeated header row is dropped and logged.
  - A row split across a page break is flagged `split_row`, **never merged**.
- **docx:** consecutive tables are joined (score 1.0) when only empty paragraphs or page breaks lie between them and they have the same column count and an identical first row.

### Step 6: output and debugging
- A deterministic JSON dump with sorted keys and stable IDs.
- A debug overlay PNG per PDF page (`page.to_image()`): cells, kept edges coloured by conf, pruned edges in red, removed noise struck through. This is the main tool for tuning.
- CLI: `python -m layer1 FILE --json out.json [--overlay dir/]`
- **All thresholds live in one `TOL` dict.** These are calibration knobs, tuned on the three real documents.

### Files
- `backend/pyproject.toml` (uv): `pdfplumber` (which brings pypdfium2 and Pillow) and `python-docx`
- `backend/layer1/model.py`: dataclasses, `TOL`, `to_json`
- `backend/layer1/docx_in.py`: steps 1–5 for docx
- `backend/layer1/pdf_in.py`: steps 1–3 and 5 for PDF
- `backend/layer1/edges.py`: step 4 (candidates, conf, jag, union-find); PDF only
- `backend/layer1/__init__.py`: format detection (magic bytes), `extract()`, `overlays()`
- `backend/layer1/__main__.py`: CLI
- `backend/layer2/keys.py`: the master key list (`TYPES`, `load`, `save`, validation); `backend/keys.json`: the list itself. No labelling code yet
- `backend/server.py`: local API and static host for the inspector UI
- `frontend/`: React + TypeScript (Vite) inspector. Tabs: 1 Removed noise, 2 Page overlay (PDF only), 3 Cells & edges (grid coloured by conf/fill/shape, plus the cell/edge inspector), 4 Clean copy (opens by default), 5 L1 JSON. A **Keys (master list)** button opens the key-list editor (`src/Keys.tsx`). `src/types.ts` mirrors `model.py` and the key list
- `backend/tests/make_fixtures.py`, `backend/tests/test_layer1.py`, `backend/tests/test_keys.py`

### Verification
- **docx is the ground truth for the PDF flow.**
  - `tests/make_fixtures.py` builds docx files with python-docx, and `soffice --headless --convert-to pdf` renders them.
  - Each docx has a header containing a company name, a footer with "Page X of Y", a logo and a "DRAFT" watermark.
  - Assert that the `blocks` from both flows are equal, ignoring `prov`, `conf` and `edges`.
  - Fixtures:
    - a plain table
    - a wrapped cell
    - a two-level spanning header
    - a vMerge row header
    - a table spanning 3 pages with a repeated header
    - two tables side by side
    - a borderless table
    - text and headings between tables
- **Edge confidence:** edges in ruled tables have conf ≥ 0.9; edges in borderless tables are ≤ 0.85; a staggered 3-box layout gives the overhanging edge conf 0 without splitting the table.
- **Noise:** every header, footer, page-number and watermark item appears in `Removed` and in no block.
- **Refusals:** an image-only page, an encrypted PDF and a docx with tracked changes each produce a refusal, never an empty output.
- **Real documents:** run the CLI on the three real documents, inspect the overlays and tune `TOL`.
- Run (in `backend/`): `uv run python -m pytest tests/`

---

## Later layers (L2 to be redesigned; L2.5–L4 planned)

### L2 (redesign, 2026-12-11)
The v3 labelling (sections / key-value pairs / tables in passes) was removed to start fresh; a copy is outside the repo. User guidance for the new design:
- **Terms:** *input matrix* = one L1 `Table` grid. *Table* = a table L2 finds inside an input matrix.
- Key-value pairs run **left to right or top to bottom**, or sit inside one cell (`Key :- value`). A **table is a key-value pattern that repeats**, down (a key row over ≥ 2 value rows) or across (a key column beside ≥ 2 value columns). One value row/column is just key-value pairs.
- Deduce from the **text content pattern** (keys: short words, abbreviations, units/tolerances in brackets, trailing `:`; values: numbers, codes, dates, measures, verdicts, names) and position. **Don't overfit** to one template or to document-specific words.
- Ground truth (key lists, what is a pair or a table) comes from reading the documents, never from our own L1/L2 output.

### Master key list (`backend/keys.json`, edited on the Keys page)
- Types: **PO** (PIs count as PO), **SI** (self-inspection report), **PSS** (product spec sheet).
- Format: `{PO|SI|PSS: {fields: [{key, aliases[]}], tables: [{key, columns: [{key, aliases[]}]}]}}`. Keys are direction-free: a key matches wherever its label sits. A table is a group of keys that repeat (down or across); two-level headers are written as paths (`Unit Pack › Barcode`).
- Matching: fold case, collapse whitespace, strip a trailing `:` / `:-`, then **exact**. No fuzzy matching.
- **Scope = the QA email's verification points only** (PO number, SKU, product name, order/offered/inspected/passed/rejected/defective quantity, inspection result, defects, remarks, product measurements and weight with tolerances, barcodes, inner/carton/pallet quantity, dimensions and weight, onsite tests). Aliases were read from the documents in `data/` (2026-12-11).
- Not in the list: anything needing images or OCR (required photos, label/barcode reading from photos), and email items no document prints as text (height for tiles, marking requirements).

### Field mapping (L2.5)
- An unmatched header is reported ("add an alias"), never guessed.
- A value that fails its field's type means the extraction is suspect, so the result is `UNVERIFIED`.
- Embeddings or an LLM are needed only if unconfigured documents appear. YAGNI until then.

### L3: comparison and mismatch gate
- Join rows on an **exact 1:1 key** (row key + section_path). No fuzzy joins.
- Normalize at compare time: locale numbers (`1,234.50` vs `1.234,50`), dates, units (pint), currency. An ambiguous parse gives `UNVERIFIED`.
- **A MISMATCH requires all of:**
  - confident extraction on both sides (cell and edge conf ≥ threshold)
  - the same canonical field
  - an exact 1:1 row key
  - an unambiguous normalization
  - a difference larger than the field's `tol`
  - both documents agreeing with their own arithmetic (qty × rate = amount, sums = totals)
  - no `field`, `split_row` or `had_image` flag on either cell

  If any check fails, the result is `UNVERIFIED`.

### L4: UI
- Show MISMATCH and UNVERIFIED in separate lists.
- Show evidence from both documents for each finding: a page + bbox crop for PDF, a table/row/column position for docx.

---

## Open questions (on hold, decide before L3)
- With three documents: compare every pair, or check against one reference document (e.g. the PO)? A reference gives one alert per wrong value.
- Do all three documents share the same columns, or does each pair share only some?
- Pass bar for L3: MISMATCH precision = 1.0 on a golden set of real labelled pairs plus synthetic pairs (a clean docx with injected changes and renamed or shuffled columns, rendered to PDF).

## Environment and commands
- Python 3.14, `uv`, Node 22, LibreOffice (`soffice`, only needed by the tests).
- Layout: `backend/` (Python: `layer1/`, `layer2/`, `server.py`, `tests/`, `pyproject.toml`) and `frontend/` (React + Vite).
- Set up: `cd backend && uv sync`; `cd frontend && npm install`.
- Tests (in `backend/`): `uv run python -m pytest tests/` (builds docx fixtures and renders them to PDF with soffice).
- CLI (in `backend/`): `uv run python -m layer1 FILE [--json out.json] [--overlay dir/]`
- Inspector UI: `cd frontend && npm run build`, then `cd backend && uv run python server.py` → http://127.0.0.1:8000.
  For UI work: run the server, plus `cd frontend && npm run dev` (Vite proxies `/api` to port 8000).
- `server.py` is stdlib only and binds to 127.0.0.1: `POST /api/extract?name=F` with the raw file bytes as the body returns `{doc, overlays}`. `GET /api/keys` returns the key list; `PUT /api/keys` validates and saves it.

## Layer 1 as built (v1): differences from the spec above, and known limits
- `Table.pruned` holds the edges below `edge_min`, for the UI and overlays. They are not used downstream.
- Lone cells become `Text` blocks (see Cell `conf`). When pruning splits a table, it becomes `{id}-0`, `{id}-1`, … with a note.
- Header/footer detection: lines in the top/bottom `margin_frac` (0.12) band, repeated at the same position (±3pt) on ≥ `repeat_frac` of pages. **Lines inside ruled tables are never candidates**, so a repeated table header row reaches stitching instead of being deleted.
- PDF cell text joins the observed lines with `\n`; docx joins paragraphs with `\n`. Compare cell text with whitespace normalized.
- Docx ids use page `p0` (docx has no pages).
- Docx grids are resolved from the XML (`gridBefore`, `gridSpan`, `vMerge`), not python-docx's cell list. Ragged rows are padded with empty cells flagged `pad`. A nested table becomes its own block `p0-t{i}n{k}` with the note `nested in table i rRcC`; its parent cell gets the flag `has_table`.
- PDF words use `extract_words` tolerances scaled to the page's median char size (`TOL.word_x`/`word_y` = 0.3 × size), so small fonts don't interleave letters.
- `Doc.stats.body_font` = the font carrying the most text. Cells and text blocks get `feat.font_differs` (None if the font is unknown): style evidence for PDFs whose fonts (`CIDFont+F1`) carry no bold.
- Known limits:
  - a ruled table without rules between items puts a whole column of items in one cell (one cell per column, lines joined with `\n`)
  - bullets are not rebuilt (only numbered lists)
  - bold that comes from a docx *table style's* conditional formatting is not read
  - borderless wrapped-cell detection is a heuristic (wrap lines must not start in the first column)
  - watermark rules (non-upright, or large light text) have no fixture yet, because LibreOffice renders docx watermarks as shapes
  - a PDF with an owner password but no open password opens normally
  - on a one-page PDF, a running header is kept as text (it cannot be learnt from repetition)
