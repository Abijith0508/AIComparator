import { useEffect, useState } from 'react'
import { DOC_TYPES, type DocType, type KeyList, type KeyName } from './types.ts'

// Aliases are typed one per line: labels may contain commas.
const lines = (s: string) => s.split('\n')

function NameRow({ n, onChange, onRemove, what }:
  { n: KeyName; onChange: (n: KeyName) => void; onRemove: () => void; what: string }) {
  return (
    <tr>
      <td><input value={n.key} placeholder={`${what} name`} onChange={(e) => onChange({ ...n, key: e.target.value })} /></td>
      <td><textarea rows={Math.max(1, n.aliases.length)} value={n.aliases.join('\n')} placeholder="labels as written in the documents, one per line"
                    onChange={(e) => onChange({ ...n, aliases: lines(e.target.value) })} /></td>
      <td><button onClick={onRemove} title={`remove ${what}`}>✕</button></td>
    </tr>
  )
}

/** Master page: the key-value fields and tables Layer 2 looks for, per document type. */
export function KeysPage() {
  const [keys, setKeys] = useState<KeyList | null>(null)
  const [type, setType] = useState<DocType>('PO')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [dirty, setDirty] = useState(false)

  useEffect(() => {
    fetch('/api/keys').then(async (r) => {
      const j = await r.json()
      if (!r.ok) throw new Error(j.error || r.statusText)
      setKeys(j)
    }).catch((e) => setMsg({ ok: false, text: `Could not load the key list: ${e.message}` }))
  }, [])

  if (!keys) return <div className="empty">{msg ? msg.text : 'Loading…'}</div>
  const cur = keys[type]
  const update = (next: KeyList[DocType]) => { setKeys({ ...keys, [type]: next }); setDirty(true); setMsg(null) }
  const setAt = <T,>(xs: T[], i: number, x: T) => xs.map((y, j) => (j === i ? x : y))
  const without = <T,>(xs: T[], i: number) => xs.filter((_, j) => j !== i)

  async function save() {
    try {
      const r = await fetch('/api/keys', { method: 'PUT', body: JSON.stringify(keys) })
      const j = await r.json()
      if (!r.ok) throw new Error(j.error || r.statusText)
      setKeys(j); setDirty(false); setMsg({ ok: true, text: 'Saved.' })
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    }
  }

  return (
    <div className="records keys">
      <div className="toolbar">
        Document type:{' '}
        {DOC_TYPES.map((t) => (
          <button key={t} className={type === t ? 'on' : ''} onClick={() => setType(t)}>
            {t} ({keys[t].fields.length + keys[t].tables.length})
          </button>
        ))}
        <button className="primary" disabled={!dirty} onClick={save}>Save</button>
        {msg && <span className={`chip ${msg.ok ? 'c-hi' : 'bad'}`}>{msg.text}</span>}
      </div>
      <p className="muted">
        Names match the document text exactly after folding case and spacing and dropping a trailing “:” or “:-”.
        No fuzzy matching: add every spelling you see as an alias.{type === 'PO' && ' PIs use the PO list.'}
      </p>

      <section>
        <h3>Key-value fields</h3>
        <table className="kv wide"><thead><tr><th>Key</th><th>Aliases</th><th /></tr></thead><tbody>
          {cur.fields.map((f, i) => (
            <NameRow key={i} n={f} what="field" onChange={(x) => update({ ...cur, fields: setAt(cur.fields, i, x) })}
                     onRemove={() => update({ ...cur, fields: without(cur.fields, i) })} />
          ))}
        </tbody></table>
        <button onClick={() => update({ ...cur, fields: [...cur.fields, { key: '', aliases: [] }] })}>+ field</button>
      </section>

      {cur.tables.map((t, i) => (
        <section key={i}>
          <h3>
            Table <input value={t.key} placeholder="table name" onChange={(e) => update({ ...cur, tables: setAt(cur.tables, i, { ...t, key: e.target.value }) })} />
            <button onClick={() => update({ ...cur, tables: without(cur.tables, i) })}>remove table</button>
          </h3>
          <div className="muted">Found by its column headers: every column below must be in the table.</div>
          <table className="kv wide"><thead><tr><th>Column</th><th>Aliases</th><th /></tr></thead><tbody>
            {t.columns.map((c, j) => (
              <NameRow key={j} n={c} what="column"
                       onChange={(x) => update({ ...cur, tables: setAt(cur.tables, i, { ...t, columns: setAt(t.columns, j, x) }) })}
                       onRemove={() => update({ ...cur, tables: setAt(cur.tables, i, { ...t, columns: without(t.columns, j) }) })} />
            ))}
          </tbody></table>
          <button onClick={() => update({ ...cur, tables: setAt(cur.tables, i, { ...t, columns: [...t.columns, { key: '', aliases: [] }] }) })}>+ column</button>
        </section>
      ))}
      <button onClick={() => update({ ...cur, tables: [...cur.tables, { key: '', columns: [{ key: '', aliases: [] }] }] })}>+ table</button>
    </div>
  )
}
