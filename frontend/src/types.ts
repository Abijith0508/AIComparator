// Mirrors backend/layer1/model.py (dataclasses → JSON). Keep in sync.
export type Json = string | number | boolean | null | Json[] | { [k: string]: Json }
export type Feat = Record<string, Json | undefined>

export interface Edge {
  src: string
  dst: string
  dir: 'R' | 'D'
  conf: number
  why: Record<string, number | string>
  feat: Feat
}

export interface Cell {
  id: string
  r: number
  c: number
  rs: number
  cs: number
  text: string
  conf: number
  flags: string[]
  feat: Feat
  prov: Feat
}

export interface Table {
  kind: 'table'
  id: string
  n_rows: number
  n_cols: number
  cells: Cell[]
  edges: Edge[]
  pruned: Edge[]
  pages: number[]
  notes: string[]
  ctx: { above?: string | null; below?: string[]; caption_match?: Json }
}

export interface Text {
  kind: 'text'
  id: string
  text: string
  feat: Feat
  prov: Feat
}

export interface Removed {
  text: string
  page: number | null
  bbox: number[] | null
  reason: string
}

export interface Refusal {
  where: string
  reason: string
}

export interface Doc {
  source: string
  format: 'pdf' | 'docx'
  blocks: (Table | Text)[]
  removed: Removed[]
  refusals: Refusal[]
  stats: Feat
}

export interface ExtractResponse {
  doc: Doc
  overlays: string[] // data:image/png;base64 URLs, one per PDF page
}

// The master key list per document type (backend/keys.json), edited on the Keys page
export type DocType = 'PO' | 'SI' | 'PSS'
export const DOC_TYPES: DocType[] = ['PO', 'SI', 'PSS']
export interface KeyName { key: string; aliases: string[] }
export type KeyList = Record<DocType, { fields: KeyName[]; tables: { key: string; columns: KeyName[] }[] }>
