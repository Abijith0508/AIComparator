import type { CSSProperties } from 'react'
import type { Cell, Json, Table } from './types.ts'

export const confClass = (c: number) => (c >= 0.9 ? 'hi' : c >= 0.5 ? 'mid' : 'lo')
export const fmt = (v: Json | undefined): string =>
  v === null || v === undefined ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)

// Cell starting at each "r,c" slot, and the slots hidden under a row/col span.
export function gridOf(t: Table) {
  const start: Record<string, Cell> = {}, covered = new Set<string>()
  for (const c of t.cells) {
    start[`${c.r},${c.c}`] = c
    for (let r = c.r; r < c.r + c.rs; r++)
      for (let k = c.c; k < c.c + c.cs; k++) if (r !== c.r || k !== c.c) covered.add(`${r},${k}`)
  }
  return { start, covered }
}

export const ALIGN: Record<string, CSSProperties['textAlign']> = { L: 'left', C: 'center', R: 'right' }
