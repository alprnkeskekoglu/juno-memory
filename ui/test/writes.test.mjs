import assert from 'node:assert/strict'
import { formatLine1, formatLine2, plain, writeState } from '../hooks/register.js'

const now = Date.parse('2026-10-19T10:00:00Z')
const usage = { context: { percent: 43 }, rateLimits: [] }
const base = { repo: 'webapp', ticket: 'ABC-333333', card_dirty: false, card_path: 'x.md' }
const m = (over = {}, mine = true) => ({ status: { ...base, writes: 12, write_cap: 50, ...over }, mine, usage, now, error: false, seen: {} })
const L1 = (mm, o) => plain(formatLine1(mm, o))
const L2 = (mm, o) => plain(formatLine2(mm, o))

// line 1 never shows the write count; only the cap, once reached, speaks on line 2
for (const over of [{}, { writes: 40 }, { writes: 50 }, { writes: 55 }]) {
  assert.doesNotMatch(L1(m(over), { cols: 140 }), /\d+\/50|✎/, JSON.stringify(over))
  assert.doesNotMatch(L1(m(over), { cols: 140, ascii: true }), /\d+\/50/, JSON.stringify(over))
}
assert.equal(writeState({ writes: 1 }), null)
assert.deepEqual(writeState({ writes: 40, write_cap: 50 }), { used: 40, cap: 50, level: 'hot' })
assert.equal(writeState({ writes: 39, write_cap: 50 }).level, 'ok')
assert.equal(writeState({ writes: 50, write_cap: 50 }).level, 'full')

// line 2 attention item only at the cap
assert.equal(L2(m({ writes: 49 }), { cols: 140 }), '')
assert.match(L2(m({ writes: 50 }), { cols: 140 }), /⚠ write cap reached/)
assert.match(L2(m({ writes: 50 }), { cols: 140, ascii: true }), /! write cap reached/)
assert.match(L2(m({ writes: 50 }), { cols: 140, lang: 'tr' }), /⚠ yazma sınırı doldu/)
assert.equal(formatLine2(m({ writes: 50 }, false), { cols: 140 }).find((s) => /write cap/.test(s.t)), undefined)
assert.equal(formatLine2(m({ writes: 50 }), { cols: 140 }).find((s) => /write cap/.test(s.t)).c, 'red')
console.log('writes.test.mjs ok')
