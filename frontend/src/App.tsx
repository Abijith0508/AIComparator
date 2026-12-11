import { useMemo, useState, type CSSProperties, type Dispatch, type SetStateAction } from 'react'
import type { Cell as CellT, Doc, Edge, ExtractResponse, Json, Removed, Table, Text } from './types.ts'
import { ALIGN, confClass, fmt, gridOf } from './util.ts'
import { KeysPage } from './Keys.tsx'

type Sel = { kind: 'cell' | 'text'; id: string } | null
type SetSel = Dispatch<SetStateAction<Sel>>
type ColorBy = 'conf' | 'fill' | 'shape'
type Tab = 'removed' | 'overlay' | 'graph' | 'clean' | 'l1json'
type IndexedCell = CellT & { table: string }
export interface Index {
  cells: Record<string, IndexedCell>
  texts: Record<string, Text>
  out: Record<string, Edge[]>
  inn: Record<string, Edge[]>
  pruned: Record<string, Edge[]>
}


export default function App() {
  const [data, setData] = useState<ExtractResponse | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [tab, setTab] = useState<Tab>('clean')
  const [sel, setSel] = useState<Sel>(null)
  const [colorBy, setColorBy] = useState<ColorBy>('conf')
  const [drag, setDrag] = useState(false)
  const [page, setPage] = useState<'inspect' | 'keys'>('inspect')

  async function upload(f: File | undefined | null) {
    if (!f) return
    setBusy(true); setError(null); setName(f.name); setSel(null); setPage('inspect')
    try {
      const res = await fetch(`/api/extract?name=${encodeURIComponent(f.name)}`, { method: 'POST', body: f })
      const json = await res.json()
      if (!res.ok) throw new Error(json.error || res.statusText)
      setData(json as ExtractResponse)
      if (!data) setTab('clean')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e)); setData(null)
    } finally {
      setBusy(false)
    }
  }

  const doc = data?.doc
  const index = useMemo(() => buildIndex(doc), [doc])

  return (
    <div
      className={`app ${drag ? 'drag' : ''}`}
      onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files[0]) }}
    >
      <header>
        <h1>Layer 1 Inspector</h1>
        <label className="pick">
          <input type="file" accept=".pdf,.docx" onChange={(e) => upload(e.target.files?.[0])} />
          {busy ? 'Extracting…' : 'Choose .docx / .pdf'}
        </label>
        <span className="muted">{name ? name : 'or drop a file anywhere'}</span>
        <button className={`keysbtn ${page === 'keys' ? 'on' : ''}`} onClick={() => setPage(page === 'keys' ? 'inspect' : 'keys')}>
          {page === 'keys' ? '← Back to document' : 'Keys (master list)'}
        </button>
      </header>

      {page === 'keys' && <KeysPage />}

      {page === 'inspect' && error && <div className="banner err">Request failed: {error}</div>}
      {page === 'inspect' && !doc && !error && <div className="empty">Upload a document to see what Layer 1 extracts.</div>}

      {page === 'inspect' && doc && (
        <>
          <Summary doc={doc} index={index} />
          {doc.refusals.length > 0 && (
            <div className="banner err">
              <b>Refused:</b>{' '}
              {doc.refusals.map((r, i) => <span key={i} className="chip bad">{r.where}: {r.reason}</span>)}
            </div>
          )}
          <nav className="tabs">
            {([
              ['Layer 1 · Extract', [
                ['removed', `Removed noise (${doc.removed.length})`],
                ...(doc.format === 'pdf' ? [['overlay', `Page overlay (${data!.overlays.length})`]] : []),
                ['graph', `Cells & edges (${doc.blocks.length})`],
                ['clean', 'Clean copy'],
                ['l1json', 'L1 JSON'],
              ]],
            ] as [string, [Tab, string][]][]).map(([title, tabs], g, groups) => {
              const n0 = groups.slice(0, g).reduce((n, [, t]) => n + t.length, 0)
              return (
                <div key={title} className="group">
                  <span className="glabel">{title}</span>
                  {tabs.map(([k, label], i) => (
                    <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>
                      <span className="step">{n0 + i + 1}</span>{label}
                    </button>
                  ))}
                </div>
              )
            })}
          </nav>

          {tab === 'graph' && (
            <div className="split">
              <main>
                <div className="toolbar">
                  Colour cells by:{' '}
                  {(['conf', 'fill', 'shape'] as const).map((k) => (
                    <button key={k} className={colorBy === k ? 'on' : ''} onClick={() => setColorBy(k)}>{k}</button>
                  ))}
                  <span className="legend">
                    <i className="hi" /> ≥ 0.9 <i className="mid" /> ≥ 0.5 <i className="lo" /> &lt; 0.5
                  </span>
                </div>
                {doc.blocks.map((b) =>
                  b.kind === 'table'
                    ? <TableBlock key={b.id} t={b} index={index} sel={sel} setSel={setSel} colorBy={colorBy} />
                    : <TextBlock key={b.id} b={b} sel={sel} setSel={setSel} />
                )}
              </main>
              <aside><Inspector sel={sel} index={index} setSel={setSel} /></aside>
            </div>
          )}
          {tab === 'clean' && <CleanView doc={doc} />}
          {tab === 'overlay' && <Overlays images={data!.overlays} />}
          {tab === 'removed' && <RemovedList removed={doc.removed} />}
          {tab === 'l1json' && <JsonView value={doc} file={`${doc.source}.layer1.json`} />}
        </>
      )}
    </div>
  )
}

export function buildIndex(doc: Doc | undefined): Index {
  const idx: Index = { cells: {}, texts: {}, out: {}, inn: {}, pruned: {} }
  const { cells, texts, out, inn, pruned } = idx
  if (!doc) return idx
  for (const b of doc.blocks) {
    if (b.kind === 'text') { texts[b.id] = b; continue }
    for (const c of b.cells) cells[c.id] = { ...c, table: b.id }
    for (const e of b.edges) {
      ;(out[e.src] ||= []).push(e)
      ;(inn[e.dst] ||= []).push(e)
    }
    for (const e of b.pruned) {
      ;(pruned[e.src] ||= []).push(e)
      ;(pruned[e.dst] ||= []).push(e)
    }
  }
  return idx
}

export function Summary({ doc, index }: { doc: Doc; index: Index }) {
  const tables = doc.blocks.filter((b): b is Table => b.kind === 'table')
  const edges = tables.flatMap((t) => t.edges)
  const low = edges.filter((e) => e.conf < 0.9).length
  const s = doc.stats || {}
  return (
    <section className="summary">
      <Stat k="format" v={doc.format} />
      <Stat k="tables" v={tables.length} />
      <Stat k="text blocks" v={Object.keys(index.texts).length} />
      <Stat k="cells" v={Object.keys(index.cells).length} />
      <Stat k="edges" v={`${edges.length} (${low} < 0.9)`} />
      <Stat k="pruned" v={tables.reduce((n, t) => n + t.pruned.length, 0)} />
      <Stat k="removed" v={doc.removed.length} />
      <Stat k="body size" v={s.body_size} />
      <Stat k="number style" v={fmt(s.num_style)} />
      <Stat k="date style" v={fmt(s.date_style)} />
    </section>
  )
}

const Stat = ({ k, v }: { k: string; v: Json | undefined }) => (
  <div className="stat"><span>{k}</span><b>{fmt(v)}</b></div>
)

export function TextBlock({ b, sel, setSel }: { b: Text; sel: Sel; setSel: SetSel }) {
  const f = b.feat || {}
  const kv = typeof f.kv === 'number' ? f.kv : null
  const on = sel?.kind === 'text' && sel.id === b.id
  return (
    <div className={`block text ${on ? 'sel' : ''}`} onClick={() => setSel({ kind: 'text', id: b.id })}>
      <div className="bhead">
        <span className="tag">TEXT</span> <code>{b.id}</code>
        {f.heading_rank != null && <span className="chip">heading {fmt(f.heading_rank)}</span>}
        {kv != null && <span className="chip">key:value @{kv}</span>}
        {f.bold && <span className="chip">bold</span>}
        {f.enum && <span className="chip">enum {fmt(f.enum)}</span>}
        {f.kw && <span className="chip">{fmt(f.kw)}</span>}
        {f.from_table && <span className="chip warn">lone cell of {fmt(f.from_table)}</span>}
        {f.struck && <span className="chip bad">struck</span>}
      </div>
      <div className={f.heading_rank != null ? 'heading' : ''}>
        {kv != null
          ? <><b>{b.text.slice(0, kv)}</b>{b.text.slice(kv)}</>
          : b.text}
      </div>
    </div>
  )
}


export function TableBlock({ t, index, sel, setSel, colorBy }:
  { t: Table; index: Index; sel: Sel; setSel: SetSel; colorBy: ColorBy }) {
  const grid = useMemo(() => gridOf(t), [t])

  const selId = sel?.kind === 'cell' ? sel.id : null
  const rel: Record<string, 'out' | 'in' | 'cut'> = {}
  if (selId) {
    for (const e of index.out[selId] || []) rel[e.dst] = 'out'
    for (const e of index.inn[selId] || []) rel[e.src] = 'in'
    for (const e of index.pruned[selId] || []) rel[e.src === selId ? e.dst : e.src] = 'cut'
  }
  const avg = t.cells.length ? t.cells.reduce((n, c) => n + c.conf, 0) / t.cells.length : 0

  return (
    <div className="block table">
      <div className="bhead">
        <span className="tag">TABLE</span> <code>{t.id}</code>
        <span className="chip">{t.n_rows} × {t.n_cols}</span>
        {t.pages.length > 0 && <span className="chip">pages {t.pages.join(', ')}</span>}
        <span className="chip">{t.edges.length} edges</span>
        {t.pruned.length > 0 && <span className="chip bad">{t.pruned.length} pruned</span>}
        <span className={`chip c-${confClass(avg)}`}>avg conf {avg.toFixed(2)}</span>
        {t.notes.map((n, i) => <span key={i} className="chip warn">{n}</span>)}
        {t.ctx?.above && <span className="chip">above: {t.ctx.above}{t.ctx.caption_match ? ' (caption)' : ''}</span>}
        {t.ctx?.below && t.ctx.below.length > 0 && <span className="chip">below: {t.ctx.below.join(', ')}</span>}
      </div>
      <div className="scroll">
        <table className="grid">
          <tbody>
            {Array.from({ length: t.n_rows }, (_, r) => (
              <tr key={r}>
                <th className="rn">{r}</th>
                {Array.from({ length: t.n_cols }, (_, k) => {
                  const key = `${r},${k}`
                  if (grid.covered.has(key)) return null
                  const c = grid.start[key]
                  if (!c) return <td key={k} className="filler" />
                  return (
                    <Cell key={k} c={c} colorBy={colorBy} on={selId === c.id} rel={rel[c.id]}
                          onClick={() => setSel({ kind: 'cell', id: c.id })} />
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

const SHAPE_COLORS: Record<string, string> = { text: '#eef', int: '#e6f7e6', dec: '#d9f2d9', money: '#cdeccd', pct: '#e0f0e0',
  date: '#fdf0d5', code: '#f3e6fa', empty: '#fafafa', null: '#f0f0f0' }


function Cell({ c, colorBy, on, rel, onClick }:
  { c: CellT; colorBy: ColorBy; on: boolean; rel?: string; onClick: () => void }) {
  const f = c.feat || {}
  const style: CSSProperties = {}
  let cls = ''
  if (colorBy === 'conf') cls = `c-${confClass(c.conf)}`
  if (colorBy === 'fill' && f.fill) style.background = `#${f.fill}`
  if (colorBy === 'shape') style.background = SHAPE_COLORS[String(f.shape)] || '#fff'
  style.textAlign = ALIGN[String(f.align)] || 'left'
  return (
    <td rowSpan={c.rs} colSpan={c.cs} style={style} onClick={onClick}
        className={`${cls} ${on ? 'sel' : ''} ${rel ? 'rel-' + rel : ''} ${f.bold ? 'b' : ''}`}
        title={`${c.id}  conf ${c.conf}  shape ${fmt(f.shape)}`}>
      <span className={c.flags.includes('struck') ? 'struck' : ''}>{c.text || ' '}</span>
      {c.flags.length > 0 && (
        <div className="flags">{c.flags.map((x) => <span key={x} className="flag">{x}</span>)}</div>
      )}
    </td>
  )
}

export function Inspector({ sel, index, setSel }: { sel: Sel; index: Index; setSel: SetSel }) {
  if (!sel) return <div className="inspector muted">Click a cell or text block to inspect it.</div>
  if (sel.kind === 'text') {
    const b = index.texts[sel.id]
    if (!b) return null
    return (
      <div className="inspector">
        <h3>Text <code>{b.id}</code></h3>
        <pre className="val">{b.text}</pre>
        <KV title="features" obj={b.feat} />
        <KV title="provenance" obj={b.prov} />
      </div>
    )
  }
  const c = index.cells[sel.id]
  if (!c) return null
  const edges = [
    ...(index.out[c.id] || []).map((e) => ({ e, other: e.dst, arrow: e.dir === 'R' ? '→' : '↓', kept: true })),
    ...(index.inn[c.id] || []).map((e) => ({ e, other: e.src, arrow: e.dir === 'R' ? '←' : '↑', kept: true })),
    ...(index.pruned[c.id] || []).map((e) => ({
      e, other: e.src === c.id ? e.dst : e.src,
      arrow: (e.src === c.id ? { R: '→', D: '↓' } : { R: '←', D: '↑' })[e.dir], kept: false,
    })),
  ]
  return (
    <div className="inspector">
      <h3>Cell <code>{c.id}</code></h3>
      <div className="row">
        <span className="chip">r{c.r} c{c.c}</span>
        <span className="chip">span {c.rs}×{c.cs}</span>
        <span className={`chip c-${confClass(c.conf)}`}>conf {c.conf}</span>
        {c.flags.map((x) => <span key={x} className="chip bad">{x}</span>)}
      </div>
      <pre className="val">{c.text || '(empty)'}</pre>
      <h4>Edges ({edges.length})</h4>
      {edges.length === 0 && <div className="muted">none</div>}
      {edges.map(({ e, other, arrow, kept }, i) => {
        const o = index.cells[other] || index.texts[other]
        return (
          <div key={i} className={`edge ${kept ? '' : 'cut'}`}>
            <div className="ehead" onClick={() => index.cells[other] && setSel({ kind: 'cell', id: other })}>
              <b className="arrow">{arrow}</b>
              <span className="other">{o ? (o.text || '(empty)').slice(0, 40) : other}</span>
              <span className={`chip c-${confClass(e.conf)}`}>{kept ? '' : 'PRUNED '}conf {e.conf}</span>
            </div>
            <div className="why">
              {Object.entries(e.why).map(([k, v]) =>
                typeof v === 'number'
                  ? <div key={k} className="bar"><span>{k}</span><i style={{ width: `${v * 100}%` }} className={confClass(v)} /><em>{v}</em></div>
                  : <div key={k} className="muted">{k}: {v}</div>
              )}
            </div>
            <div className="efeat">
              {Object.entries(e.feat).map(([k, v]) => (
                <span key={k} className={`chip ${v === true ? 'warn' : ''}`}>{k}: {fmt(v)}</span>
              ))}
            </div>
          </div>
        )
      })}
      <KV title="features" obj={c.feat} />
      <KV title="provenance" obj={c.prov} />
    </div>
  )
}

const KV = ({ title, obj }: { title: string; obj: Record<string, Json | undefined> | undefined }) => (
  <>
    <h4>{title}</h4>
    <table className="kv">
      <tbody>
        {Object.entries(obj || {}).map(([k, v]) => (
          <tr key={k}><td>{k}</td><td className={v === null || v === undefined ? 'muted' : ''}>{fmt(v)}</td></tr>
        ))}
      </tbody>
    </table>
  </>
)

// The cleaned document as it reads: text blocks and tables in reading order, noise removed.
export function CleanView({ doc }: { doc: Doc }) {
  if (!doc.blocks.length) return <div className="empty">Nothing was extracted.</div>
  return (
    <div className="tables">
      {doc.blocks.map((b) => {
        if (b.kind === 'text') {
          const f = b.feat || {}
          return <p key={b.id} title={b.id} className="clean-text"
                    style={{ fontWeight: f.heading_rank != null || f.bold ? 700 : undefined }}>{b.text}</p>
        }
        const { start, covered } = gridOf(b)
        return (
          <section key={b.id}>
            <div className="scroll">
              <table className="plain" title={b.id}>
                <tbody>
                  {Array.from({ length: b.n_rows }, (_, r) => (
                    <tr key={r}>
                      {Array.from({ length: b.n_cols }, (_, k) => {
                        if (covered.has(`${r},${k}`)) return null
                        const c = start[`${r},${k}`]
                        if (!c) return <td key={k} />
                        const f = c.feat || {}
                        return (
                          <td key={k} rowSpan={c.rs} colSpan={c.cs} title={c.id}
                              style={{ background: f.fill ? `#${f.fill}` : undefined, textAlign: ALIGN[String(f.align)],
                                       fontWeight: f.bold ? 700 : undefined }}>
                            <span className={c.flags.includes('struck') ? 'struck' : ''}>{c.text}</span>
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )
      })}
    </div>
  )
}

export function Overlays({ images }: { images: string[] }) {
  return (
    <div className="overlays">
      <div className="legend">
        <i style={{ background: '#2850ff55' }} /> table cell
        <i style={{ background: '#78787855' }} /> text block
        <i className="hi" /> edge ≥ 0.9
        <i className="mid" /> edge 0.5–0.9
        <i style={{ background: '#e61e1e' }} /> pruned edge / removed noise
      </div>
      {images.map((src, i) => (
        <figure key={i}><figcaption>Page {i + 1}</figcaption><img src={src} alt={`page ${i + 1}`} /></figure>
      ))}
    </div>
  )
}

export function RemovedList({ removed }: { removed: Removed[] }) {
  const counts = removed.reduce<Record<string, number>>((m, r) => ({ ...m, [r.reason]: (m[r.reason] || 0) + 1 }), {})
  return (
    <div className="removed">
      <div className="row">{Object.entries(counts).map(([k, n]) => <span key={k} className="chip">{k}: {n}</span>)}</div>
      <table className="kv wide">
        <thead><tr><th>reason</th><th>page</th><th>text</th><th>bbox</th></tr></thead>
        <tbody>
          {removed.map((r, i) => (
            <tr key={i}><td>{r.reason}</td><td>{fmt(r.page)}</td><td>{r.text || <span className="muted">(no text)</span>}</td><td className="muted">{fmt(r.bbox)}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function JsonView({ value, file }: { value: unknown; file: string }) {
  const text = useMemo(() => JSON.stringify(value, null, 1), [value])
  const download = () => {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([text], { type: 'application/json' }))
    a.download = file
    a.click()
  }
  return (
    <div className="json">
      <button onClick={download}>Download JSON</button>
      <pre>{text}</pre>
    </div>
  )
}
