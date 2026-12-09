import { useMemo, useState } from 'react'

const confClass = (c) => (c >= 0.9 ? 'hi' : c >= 0.5 ? 'mid' : 'lo')
const fmt = (v) =>
  v === null || v === undefined ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)

export default function App() {
  const [data, setData] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [name, setName] = useState('')
  const [tab, setTab] = useState('blocks')
  const [sel, setSel] = useState(null) // {kind: 'cell'|'text', id}
  const [colorBy, setColorBy] = useState('conf')
  const [drag, setDrag] = useState(false)

  async function upload(file) {
    if (!file) return
    setBusy(true); setError(null); setName(file.name); setSel(null)
    try {
      const res = await fetch(`/api/extract?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file })
      const json = await res.json()
      if (!res.ok) throw new Error(json.error || res.statusText)
      setData(json); setTab('blocks')
    } catch (e) {
      setError(String(e.message || e)); setData(null)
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
          <input type="file" accept=".pdf,.docx" onChange={(e) => upload(e.target.files[0])} />
          {busy ? 'Extracting…' : 'Choose .docx / .pdf'}
        </label>
        <span className="muted">{name ? name : 'or drop a file anywhere'}</span>
      </header>

      {error && <div className="banner err">Request failed: {error}</div>}
      {!doc && !error && <div className="empty">Upload a document to see what Layer 1 extracts.</div>}

      {doc && (
        <>
          <Summary doc={doc} index={index} />
          {doc.refusals.length > 0 && (
            <div className="banner err">
              <b>Refused:</b>{' '}
              {doc.refusals.map((r, i) => <span key={i} className="chip bad">{r.where}: {r.reason}</span>)}
            </div>
          )}
          <nav className="tabs">
            {[
              ['blocks', `Blocks (${doc.blocks.length})`],
              ...(doc.format === 'pdf' ? [['overlay', `Page overlays (${data.overlays.length})`]] : []),
              ['removed', `Removed (${doc.removed.length})`],
              ['json', 'JSON'],
            ].map(([k, label]) => (
              <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{label}</button>
            ))}
          </nav>

          {tab === 'blocks' && (
            <div className="split">
              <main>
                <div className="toolbar">
                  Colour cells by:{' '}
                  {['conf', 'fill', 'shape'].map((k) => (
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
          {tab === 'overlay' && <Overlays images={data.overlays} />}
          {tab === 'removed' && <RemovedList removed={doc.removed} />}
          {tab === 'json' && <JsonView doc={doc} />}
        </>
      )}
    </div>
  )
}

export function buildIndex(doc) {
  const cells = {}, texts = {}, out = {}, inn = {}, pruned = {}
  if (!doc) return { cells, texts, out, inn, pruned }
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
  return { cells, texts, out, inn, pruned }
}

export function Summary({ doc, index }) {
  const tables = doc.blocks.filter((b) => b.kind === 'table')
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

const Stat = ({ k, v }) => (
  <div className="stat"><span>{k}</span><b>{fmt(v)}</b></div>
)

export function TextBlock({ b, sel, setSel }) {
  const f = b.feat || {}
  const on = sel?.kind === 'text' && sel.id === b.id
  return (
    <div className={`block text ${on ? 'sel' : ''}`} onClick={() => setSel({ kind: 'text', id: b.id })}>
      <div className="bhead">
        <span className="tag">TEXT</span> <code>{b.id}</code>
        {f.heading_rank != null && <span className="chip">heading {f.heading_rank}</span>}
        {f.kv != null && <span className="chip">key:value @{f.kv}</span>}
        {f.bold && <span className="chip">bold</span>}
        {f.enum && <span className="chip">enum {f.enum}</span>}
        {f.kw && <span className="chip">{f.kw}</span>}
        {f.from_table && <span className="chip warn">lone cell of {f.from_table}</span>}
        {f.struck && <span className="chip bad">struck</span>}
      </div>
      <div className={f.heading_rank != null ? 'heading' : ''}>
        {f.kv != null
          ? <><b>{b.text.slice(0, f.kv)}</b>{b.text.slice(f.kv)}</>
          : b.text}
      </div>
    </div>
  )
}

export function TableBlock({ t, index, sel, setSel, colorBy }) {
  const grid = useMemo(() => {
    const start = {}, covered = new Set()
    for (const c of t.cells) {
      start[`${c.r},${c.c}`] = c
      for (let r = c.r; r < c.r + c.rs; r++)
        for (let k = c.c; k < c.c + c.cs; k++) if (r !== c.r || k !== c.c) covered.add(`${r},${k}`)
    }
    return { start, covered }
  }, [t])

  const selId = sel?.kind === 'cell' ? sel.id : null
  const rel = {}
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
        {t.ctx?.below?.length > 0 && <span className="chip">below: {t.ctx.below.join(', ')}</span>}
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

const SHAPE_COLORS = { text: '#eef', int: '#e6f7e6', dec: '#d9f2d9', money: '#cdeccd', pct: '#e0f0e0',
  date: '#fdf0d5', code: '#f3e6fa', empty: '#fafafa', null: '#f0f0f0' }

function Cell({ c, colorBy, on, rel, onClick }) {
  const f = c.feat || {}
  const style = {}
  let cls = ''
  if (colorBy === 'conf') cls = `c-${confClass(c.conf)}`
  if (colorBy === 'fill' && f.fill) style.background = `#${f.fill}`
  if (colorBy === 'shape') style.background = SHAPE_COLORS[f.shape] || '#fff'
  style.textAlign = { L: 'left', C: 'center', R: 'right' }[f.align] || 'left'
  return (
    <td rowSpan={c.rs} colSpan={c.cs} style={style} onClick={onClick}
        className={`${cls} ${on ? 'sel' : ''} ${rel ? 'rel-' + rel : ''} ${f.bold ? 'b' : ''}`}
        title={`${c.id}  conf ${c.conf}  shape ${f.shape}`}>
      <span className={c.flags.includes('struck') ? 'struck' : ''}>{c.text || ' '}</span>
      {c.flags.length > 0 && (
        <div className="flags">{c.flags.map((x) => <span key={x} className="flag">{x}</span>)}</div>
      )}
    </td>
  )
}

export function Inspector({ sel, index, setSel }) {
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

const KV = ({ title, obj }) => (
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

export function Overlays({ images }) {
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

export function RemovedList({ removed }) {
  const counts = removed.reduce((m, r) => ({ ...m, [r.reason]: (m[r.reason] || 0) + 1 }), {})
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

export function JsonView({ doc }) {
  const text = useMemo(() => JSON.stringify(doc, null, 1), [doc])
  const download = () => {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([text], { type: 'application/json' }))
    a.download = `${doc.source}.layer1.json`
    a.click()
  }
  return (
    <div className="json">
      <button onClick={download}>Download JSON</button>
      <pre>{text}</pre>
    </div>
  )
}
