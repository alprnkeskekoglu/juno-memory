import assert from 'node:assert/strict'
import { formatLine2, line2Items, plain } from '../hooks/register.js'

const now = Date.parse('2026-10-19T10:00:00Z')
const base = { repo: 'webapp', ticket: 'ABC-1', card_dirty: false, card_path: 'x.md' }
const m = (over = {}) => ({ status: { ...base, ...over }, mine: true, usage: { rateLimits: [] }, now, error: false, seen: {} })
const L2 = (mm, o) => plain(formatLine2(mm, o))
const silent = { days: 3, cause: 'no repo root' }

// shown only when the engine set the field
assert.equal(L2(m(), { cols: 140 }), '')
assert.match(L2(m({ silent }), { cols: 140 }), /⚠ no memory for 3d/)
assert.match(L2(m({ silent }), { cols: 140, ascii: true }), /! no memory for 3d/)
assert.match(L2(m({ silent }), { cols: 140, lang: 'tr' }), /⚠ 3 gündür kayıt yok/)
for (const bad of [null, {}, { days: 'x' }, { days: 0 }, { days: -1 }]) {
  assert.equal(L2(m({ silent: bad }), { cols: 140 }), '', JSON.stringify(bad))
}

// pressing it opens the doctor pane, like the hook-error item
const items = line2Items({ ...base, silent, errors_24h: 2 }, {})
assert.deepEqual(items.map((s) => s.press), ['doctor', 'doctor'])
assert.equal(items[1].c, '#ff8c00')
console.log('silent.test.mjs ok')
