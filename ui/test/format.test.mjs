import assert from 'node:assert/strict'
import {
  advanceSeen, bandChildren, bar, pie, capsFrom, countdown, debugLine, dotCount, formatLine1, formatLine2, formatStatus,
  labelFor, levelColor, line2Items, modelLabel, pace, pickStatus, plain, projectedPercent, readStatus, sessionStatusPaths, sortedWindows, statusPaths, weekWarning,
} from '../hooks/register.js'

const now = Date.parse('2026-10-19T10:00:00Z')
const H = 3600 * 1000
const fh = { kind: 'five_hour', percentUsed: 12, resetsAt: new Date(now + 3 * H + 51 * 60000).toISOString() }
// 3.5 days left: 50% of the window elapsed.
const wk = (p, left = 3.5 * 24 * H) => ({ kind: 'seven_day', percentUsed: p, resetsAt: new Date(now + left).toISOString() })
const usage = { context: { percent: 43 }, rateLimits: [fh, wk(58)] }
const status = { repo: 'webapp', ticket: 'ABC-333333', card_dirty: false, card_path: 'Projects/x/handoff.md' }
const m = (over = {}) => ({ status, mine: true, usage, now, error: false, seen: {}, ...over })
const L1 = (mm, o) => plain(formatLine1(mm, o))
const segsOf = (mm, o) => formatLine1(mm, o)
const find = (segs, text) => segs.find((s) => s.t.includes(text))

// bars: default is five dots, filled ● (threshold colour), empty ○ (dimmed); filled = round(percent / 20), none under 10
assert.equal(bar(0), '○○○○○')
assert.equal(bar(6), '○○○○○')
assert.equal(bar(10), '●○○○○')
assert.equal(bar(25), '●○○○○')
assert.equal(bar(49), '●●○○○')
assert.equal(bar(50), '●●●○○')
assert.equal(bar(62), '●●●○○')
assert.equal(bar(99), '●●●●●')
assert.equal(bar(100), '●●●●●')
assert.equal(bar(43), '●●○○○')
assert.equal(bar(43).length, 5)
assert.equal(bar(12), '●○○○○')
assert.equal(bar(250), '●●●●●')
assert.equal(bar(-5), '○○○○○')
for (const [p, n] of [[0, 0], [6, 0], [9.9, 0], [10, 1], [25, 1], [30, 2], [49, 2], [50, 3], [62, 3], [99, 5], [100, 5]]) {
  assert.equal(dotCount(p), n, `dotCount(${p})`)
}
// ascii fallback
assert.equal(bar(0, true), '[-----]')
assert.equal(bar(60, true), '[###--]')
assert.equal(bar(100, true), '[#####]')
// opt-in eighth-block bars (JUNO_UI_FINE_BARS=1)
assert.equal(bar(50, false, true), '██▌░░')
assert.equal(bar(43, false, true), '██▏░░')
assert.equal(bar(12, false, true), '▋░░░░')
assert.equal(bar(49, false, true), '██▌░░')
assert.equal(bar(62, false, true), '███▏░')
// default: exactly 5 dots, only ● and ○, filled count = dotCount for every percent
for (let p = 0; p <= 100; p++) {
  const b = [...bar(p)]
  assert.equal(b.length, 5, `dots ${p}`)
  assert.ok(b.every((c) => c === '●' || c === '○'), `dots ${p} glyphs`)
  assert.equal(b.filter((c) => c === '●').length, dotCount(p), `dots ${p} filled`)
}
// fine mode: 5 cells, track = 5 - full - partial, at most one partial
for (let p = 0; p <= 100; p++) {
  const b = [...bar(p, false, true)]
  const full = b.filter((c) => c === '█').length
  const partial = b.filter((c) => '▏▎▍▌▋▊▉'.includes(c)).length
  assert.equal(b.length, 5, `fine ${p}`)
  assert.ok(partial <= 1, `fine ${p} partials`)
  assert.equal(b.filter((c) => c === '░').length, 5 - full - partial, `fine track ${p}`)
}

// model labels
assert.equal(modelLabel('claude-opus-5-5', 'full'), 'opus 5.5')
assert.equal(modelLabel('claude-sonnet-5-5', 'full'), 'sonnet 5.5')
assert.equal(modelLabel('claude-haiku-4-5', 'full'), 'haiku 4.5')
assert.equal(modelLabel('claude-opus-5-5[1m]', 'full'), 'opus 5.5·1M')
assert.equal(modelLabel('claude-opus-5-5-20260101', 'num'), 'opus 5.5')
assert.equal(modelLabel('claude-opus-5-5', 'tiny'), 'opus')
assert.equal(modelLabel('claude-opus-5-5[1m]', 'tiny'), 'opus·1M')
assert.equal(modelLabel('mystery-model', 'full'), 'mystery-model')
assert.equal(modelLabel('x'.repeat(30), 'full'), 'x'.repeat(20))
assert.equal(modelLabel(undefined, 'full'), '')
assert.equal(modelLabel('', 'full'), '')

// colour thresholds
for (const [p, c] of [[0, null], [49.9, null], [50, 'yellow'], [69, 'yellow'], [70, '#ff8c00'], [89, '#ff8c00'], [90, 'red'], [100, 'red']]) {
  assert.equal(levelColor(p), c, `levelColor(${p})`)
}

// the meter is one pie character, then the number, both in the threshold colour (dim below 50)
for (const [p, ch] of [[0, '○'], [9, '○'], [10, '◔'], [37, '◔'], [38, '◑'], [62, '◑'], [63, '◕'], [87, '◕'], [88, '●'], [100, '●'], [250, '●'], [-5, '○']]) {
  assert.equal(pie(p), ch, `pie(${p})`)
}
for (const p of [11, 55, 75, 95]) {
  const segs = formatLine1(m({ usage: { context: { percent: p }, rateLimits: [] } }), { cols: 120 })
  const ps = find(segs, pie(p)); const num = find(segs, `${p}%`)
  assert.ok(plain(segs).includes(`ctx ${pie(p)} ${p}%`), `${p}%`)
  const color = levelColor(p)
  for (const x of [ps, num]) color ? assert.equal(x.c, color) : assert.equal(x.dim, true)
}
// fine and ascii keep their five-cell bars
assert.ok(L1(m({ usage: { context: { percent: 49 }, rateLimits: [] } }), { cols: 120, fine: true }).includes('ctx ██▌░░ 49%'))
assert.ok(L1(m({ usage: { context: { percent: 60 }, rateLimits: [] } }), { cols: 120, ascii: true }).includes('ctx [###--] 60%'))

// line 1 at several widths
const wide = L1(m(), { cols: 120 })
assert.ok(wide.startsWith(' juno │ ABC-333333 · card ✓ '))
assert.ok(wide.endsWith('ctx ◑ 43%  5h ◔ 12% 3h51  wk ◑ 58%'), wide)
assert.equal(L1(m(), { cols: 80 }), L1(m(), { cols: 140 }))
const low = L1(m(), { cols: 70 })
assert.ok(low.endsWith('ctx ◑ 43%  5h ◔ 12%  wk ◑ 58%'), low)
assert.ok(!low.includes('3h51'))
const tiny = L1(m(), { cols: 50 })
assert.ok(tiny.startsWith(' juno │ ABC-333333 · ✓ '), tiny)
assert.ok(tiny.endsWith('ctx 43%  wk 58%'), tiny)
assert.ok(!tiny.includes('5h'))
assert.ok([...tiny].length <= 50)
// left-aligned: no flex spacer pushes the meters to the edge
assert.ok(wide.includes('  │  ctx '), wide)
assert.ok(L1(m({ status: { ...status, card_dirty: true } }), { cols: 50 }).includes('ABC-333333 · ●'))
// no width known: fixed gap
assert.ok(L1(m(), {}).includes('card ✓  │  ctx'))
// model label after "juno │", dropped version at the narrowest width
const withModel = (over = {}) => m({ modelId: 'claude-opus-5-5', ...over })
assert.ok(L1(withModel(), { cols: 120 }).startsWith(' juno │ opus 5.5 · ABC-333333 · card ✓  │  ctx '))
assert.ok(L1(withModel({ modelId: 'claude-sonnet-5-5[1m]' }), { cols: 120 }).startsWith(' juno │ sonnet 5.5·1M · ABC-333333'))
assert.ok(L1(withModel(), { cols: 50 }).startsWith(' juno │ opus · ABC-333333 · ✓  │  ctx 43%  wk 58%'))
assert.ok(L1(withModel({ status: null }), { cols: 100 }).startsWith(' juno │ opus 5.5 · idle'))
assert.ok(L1(withModel({ modelId: 'mystery-model' }), { cols: 120 }).startsWith(' juno │ mystery-model · ABC-333333'))
assert.equal(L1(withModel({ error: true }), { cols: 100 }), ' juno │ ?')
// Claude Code's own band content is kept beneath ours, engine references included
const rowA = { type: 'Box', id: 'a' }
const engineRef = { type: 'engine', ref: 0 }
const pluginTree = { type: 'Box', id: 'other' }
assert.deepEqual(bandChildren([rowA], engineRef), [rowA, engineRef])
assert.deepEqual(bandChildren([rowA], pluginTree), [rowA, pluginTree])
assert.deepEqual(bandChildren([rowA], undefined), [rowA])
// repo when no ticket; omit missing parts
assert.ok(L1(m({ status: { repo: 'webapp' } }), { cols: 100 }).startsWith(' juno │ webapp · card ✓'))
assert.ok(L1(m({ status: {} }), { cols: 100 }).startsWith(' juno │ card ✓'))
assert.ok(L1(m({ status: { ticket: null, repo: 'webapp' } }), { cols: 100 }).startsWith(' juno │ webapp · card ✓'))
assert.ok(L1(m({ status: { ticket: 'T-1', card_dirty: true } }), { cols: 100 }).includes('T-1 · ● dirty'))
// ticket and repo only from this session's own status
assert.ok(L1(m({ mine: false, status: { repo: 'webapp', ticket: 'T-1' } }), { cols: 100 }).startsWith(' juno │ card ✓'))
assert.ok(L1(m({ mine: undefined }), { cols: 100 }).startsWith(' juno │ card ✓'))
assert.ok(L1(m({ status: { ticket: null, repo: null, card_dirty: true } }), { cols: 100 }).startsWith(' juno │ ● dirty'))
// width never exceeded
for (const cols of [30, 45, 59, 60, 79, 80, 109, 110, 200]) {
  const t = L1(m({ usage: { context: { percent: 95 }, rateLimits: [fh, wk(99), { kind: 'x_extra', percentUsed: 5 }] } }), { cols })
  assert.ok([...t].length <= cols, `${cols}: ${[...t].length}`)
}

// idle and error
const idle = L1(m({ status: null }), { cols: 100 })
assert.ok(idle.startsWith(' juno │ idle'))
assert.ok(idle.includes('ctx ◑ 43%'))
assert.equal(L1(m({ error: true }), { cols: 100 }), ' juno │ ?')
assert.deepEqual(formatLine1(m({ error: true }), {}), [{ t: ' juno │ ?', dim: true }])
assert.deepEqual(formatLine2(m({ error: true, status: { ...status, errors_24h: 3 } }), {}), [])
assert.equal(L1(m({ error: true }), { ascii: true }), ' juno | ?')

// meters: colours, warn, hide ctx, n/a, ordering, other kinds
const hot = segsOf(m({ usage: { context: { percent: 95 }, rateLimits: [] } }), { cols: 120 })
assert.equal(find(hot, '95%').c, 'red')
assert.ok(plain(hot).includes('95%⚠'))
assert.equal(find(segsOf(m({ usage: { context: { percent: 75 }, rateLimits: [] } }), { cols: 120 }), '75%').c, '#ff8c00')
assert.equal(find(segsOf(m({ usage: { context: { percent: 55 }, rateLimits: [] } }), { cols: 120 }), '55%').c, 'yellow')
assert.equal(find(segsOf(m({ usage: { context: { percent: 10 }, rateLimits: [] } }), { cols: 120 }), '10%').dim, true)
assert.ok(!plain(segsOf(m({ usage: { context: { percent: 89 }, rateLimits: [] } }), { cols: 120 })).includes('⚠'))
const noCtx = L1(m({ usage: { context: {}, rateLimits: [] } }), { cols: 100 })
assert.ok(!noCtx.includes('ctx') && noCtx.endsWith('5h n/a  wk n/a'), noCtx)
assert.ok(L1(m({ usage: undefined }), { cols: 100 }).endsWith('5h n/a  wk n/a'))
const opus = { kind: 'seven_day_opus', percentUsed: 48, resetsAt: wk(1).resetsAt }
const ord = (rl) => L1(m({ usage: { context: {}, rateLimits: rl } }), { cols: 120 })
assert.equal(ord([opus, wk(58), fh]), ord([fh, opus, wk(58)]))
assert.ok(ord([opus, wk(58), fh]).indexOf('5h') < ord([opus, wk(58), fh]).indexOf('wk'))
assert.ok(ord([opus, wk(58), fh]).indexOf('wk') < ord([opus, wk(58), fh]).indexOf('seven_day_opus'))
assert.ok(ord([opus, wk(58), fh]).endsWith('seven_day_opus ◑ 48%'))
assert.ok(L1(m({ usage: { context: {}, rateLimits: [fh] } }), { cols: 100 }).endsWith('5h ◔ 12% 3h51  wk n/a'))
assert.deepEqual(sortedWindows([wk(1), wk(9)]).map((w) => w.percentUsed), [9])
assert.equal(labelFor('seven_day'), 'wk')
assert.equal(labelFor('spend_limit'), 'spend_limit')
const elapsed40 = 4.2 * 24 * H // 40% of the 7-day window elapsed
const elapsed75 = 1.75 * 24 * H // 75% elapsed
assert.equal(pace(58, wk(58).resetsAt, now), 8)
// line 1 has no pace number
assert.ok(!/[⇡⇣]/.test(L1(m({ usage: { context: {}, rateLimits: [wk(70, elapsed40)] } }), { cols: 120 })))

// weekly warning: 70% or more, or more than 10 points ahead of the elapsed time; projection is linear
const wkSegs = (p, left) => segsOf(m({ usage: { context: {}, rateLimits: [wk(p, left)] } }), { cols: 120 })
const wkLabel = (p, left) => find(wkSegs(p, left), 'wk')
const projSeg = (p, left) => find(wkSegs(p, left), '→')
assert.equal(weekWarning(58, wk(58).resetsAt, now), false) // +8
assert.equal(weekWarning(60, wk(60).resetsAt, now), false) // exactly +10
assert.equal(weekWarning(61, wk(61).resetsAt, now), true) // +11
assert.equal(weekWarning(70, wk(70, elapsed75).resetsAt, now), true) // 70% even under headroom
assert.equal(weekWarning(69, wk(69, elapsed75).resetsAt, now), false)
assert.equal(weekWarning('x', wk(1).resetsAt, now), false)
assert.equal(projectedPercent(58, wk(58).resetsAt, now), 116)
assert.equal(projectedPercent(72, wk(72, elapsed75).resetsAt, now), 96)
assert.equal(projectedPercent(5, wk(5, 6.95 * 24 * H).resetsAt, now), null) // under 5% elapsed
assert.equal(projectedPercent(5, 'bad', now), null)
assert.equal(wkLabel(58).dim, true); assert.equal(projSeg(58), undefined)
assert.equal(wkLabel(65).c, '#ff8c00'); assert.equal(wkLabel(65).bold, true)
assert.equal(projSeg(65).t, ' →130%'); assert.equal(projSeg(65).c, 'red')
assert.equal(projSeg(72, elapsed75).t, ' →96%'); assert.equal(projSeg(72, elapsed75).c, '#ff8c00')
assert.ok(L1(m({ usage: { context: {}, rateLimits: [wk(65)] } }), { cols: 120, ascii: true }).endsWith('65% ->130%'))
assert.ok(L1(m({ usage: { context: {}, rateLimits: [wk(65)] } }), { cols: 70 }).endsWith('wk ◕ 65%'))

// no cost and no cache on the band
assert.ok(!/\$|cache/.test(L1(m({ usage: { context: { percent: 43 }, rateLimits: [fh, wk(58)], cost: { usd: 4.2 } } }), { cols: 140 })))

// line 2: priority, content, expiry
const full = m({
  status: { ...status, card_dirty: true, errors_24h: 2, last_rule: { scope: 'repo:webapp', text: 'y'.repeat(80) } },
  usage: { context: { percent: 10 }, rateLimits: [fh, wk(93)] },
  seen: { ruleAt: now - 5000, reminderAt: now - 1000 },
})
assert.equal(formatLine2(full, { cols: 400 }).length > 0, true)
assert.equal(plain(formatLine2(full, { cols: 400 })),
  ' ╰ ⚠ 2 hook errors in 24h — juno doctor  ·  ▸ handoff card out of date: Projects/x/handoff.md' +
  '  ·  + rule added (repo:webapp) ' + 'y'.repeat(50) + '  ·  ▸ handoff reminder sent')
assert.deepEqual(line2Items(full.status, full.usage, now, full.seen).map((s) => s.c), ['red', '#ff8c00', 'green', undefined])
const only = (over) => plain(formatLine2(m(over), { cols: 200 }))
assert.equal(only({}), '')
assert.equal(formatLine2(m(), {}).length, 0)
assert.equal(only({ status: { ...status, errors_24h: 0 } }), '')
assert.equal(only({ status: { ...status, card_dirty: true, card_path: null } }), ' ╰ ▸ handoff card out of date')
assert.equal(only({ status: { ...status, card_dirty: true, card_auto: true } }), '')
assert.equal(only({ status: { ...status, last_rule: 'plain text' }, seen: { ruleAt: now - 59999 } }), ' ╰ + rule added (?) plain text')
assert.equal(only({ seen: { ruleAt: now - 60000 } }), '')
assert.equal(only({ seen: { ruleAt: null, reminderAt: now - 61000 } }), '')
assert.equal(only({ seen: { reminderAt: now - 59000 } }), ' ╰ ▸ handoff reminder sent')
// a limit at 90% or more is red on line 1 and not repeated here
assert.equal(only({ usage: { context: {}, rateLimits: [{ kind: 'five_hour', percentUsed: 95 }] } }), '')
// truncation with ellipsis
const cut = plain(formatLine2(full, { cols: 40 }))
assert.equal([...cut].length, 40)
assert.ok(cut.endsWith('…'))
assert.ok(cut.startsWith(' ╰ ⚠ 2 hook errors in 24h'))

// NO_COLOR / ASCII / fine bars
assert.deepEqual(capsFrom({}), { ascii: false, color: true, fine: false })
assert.deepEqual(capsFrom({ NO_COLOR: '1' }), { ascii: false, color: false, fine: false })
assert.deepEqual(capsFrom({ NO_COLOR: '' }), { ascii: false, color: true, fine: false })
assert.equal(capsFrom({ TERM: 'dumb' }).ascii, true)
assert.equal(capsFrom({ LANG: 'C' }).ascii, true)
assert.equal(capsFrom({ LANG: 'en_US.UTF-8' }).ascii, false)
assert.equal(capsFrom({ LANG: 'C', LC_ALL: 'en_US.utf8' }).ascii, false)
assert.equal(capsFrom({ JUNO_UI_ASCII: '1', LANG: 'en_US.UTF-8' }).ascii, true)
assert.equal(capsFrom({ JUNO_UI_FINE_BARS: '1' }).fine, true)
assert.equal(capsFrom({ JUNO_UI_FINE_BARS: '0' }).fine, false)
const a1 = L1(m({ usage: { context: { percent: 95 }, rateLimits: [fh, wk(38)] } }), { cols: 120, ascii: true })
assert.ok(a1.startsWith(' juno | ABC-333333 · card ok'), a1)
assert.ok(a1.includes('ctx [#####] 95%!'))
assert.ok(a1.includes('5h [#----] 12% 3h51'))
assert.ok(a1.endsWith('wk [##---] 38%'), a1)
assert.ok(/^[\x20-\x7e·]*$/.test(a1), a1)
const a2 = plain(formatLine2(m({ status: { ...status, card_dirty: true, errors_24h: 1 } }), { cols: 200, ascii: true }))
assert.equal(a2, ' `- ! 1 hook errors in 24h -- juno doctor  ·  > handoff card out of date: Projects/x/handoff.md')
assert.ok(L1(m({ status: { ...status, card_dirty: true } }), { cols: 100, ascii: true }).includes('* dirty'))

// card_auto (mode "end"): no card marker, no dangling separator
const auto = { ...status, card_auto: true }
for (const dirty of [false, true]) {
  const st = { ...auto, card_dirty: dirty }
  const w1 = L1(m({ status: st }), { cols: 100 })
  assert.ok(!w1.includes('card') && !w1.includes('dirty') && !w1.includes('✓') && !w1.includes('●  '), w1)
  assert.ok(w1.includes('ABC-333333  │  ctx'), w1)
  assert.ok(!w1.includes(' ·  │'), w1)
  const n1 = L1(m({ status: st }), { cols: 50 })
  assert.ok(n1.startsWith(' juno │ ABC-333333  │  ctx') && !n1.includes('●') && !n1.includes('✓'), n1)
  const c1 = L1(m({ status: st }), { cols: 100, ascii: true })
  assert.ok(!c1.includes('dirty') && !c1.includes('card') && !c1.includes('ok') && c1.includes('ABC-333333  |  ctx'), c1)
  assert.ok(L1(m({ status: { ...st, ticket: null, repo: null } }), { cols: 100 }).startsWith(' juno │'))
}
assert.ok(!L1(m({ status: { ...auto, ticket: null, repo: null } }), { cols: 100 }).includes('card'))
assert.ok(!L1(m({ status: { ...auto, card_dirty: true } }), { cols: 100 }).match(/ · {1,2}│/))

// formatStatus joins both lines
assert.equal(formatStatus(m(), { cols: 100 }).includes('\n'), false)
assert.equal(formatStatus(full, { cols: 200 }).split('\n').length, 2)

// debug, seen
assert.equal(debugLine([{ kind: 'seven_day', percentUsed: 1, resetsAt: 'x', extra: 1 }]), 'rateLimits [{"kind":"seven_day","percentUsed":1,"resetsAt":"x"}]')
const first = advanceSeen(undefined, { rules_added_seq: 7, last_reminder_seq: 3 }, now)
assert.deepEqual(first, { rules: 7, reminder: 3, ruleAt: null, reminderAt: null })
assert.deepEqual(advanceSeen(first, { rules_added_seq: 7, last_reminder_seq: 3 }, now + 2000), first)
assert.deepEqual(advanceSeen(first, { rules_added_seq: 8, last_reminder_seq: 3 }, now + 2000), { rules: 8, reminder: 3, ruleAt: now + 2000, reminderAt: null })
assert.deepEqual(advanceSeen({ ...first, ruleAt: 5 }, { rules_added_seq: 7, last_reminder_seq: 4 }, now + 4000), { rules: 7, reminder: 4, ruleAt: 5, reminderAt: now + 4000 })
// status.json paths: JUNO_STATE wins, empty counts as unset, else macOS then XDG under HOME
const macDir = '/home/a/Library/Application Support/juno'
const xdgDir = '/home/a/.local/state/juno'
assert.deepEqual(statusPaths({ HOME: '/home/a', JUNO_STATE: '/tmp/state' }), ['/tmp/state/status.json'])
assert.deepEqual(statusPaths({ HOME: '/home/a', JUNO_STATE: '/tmp/state/' }), ['/tmp/state/status.json'])
assert.deepEqual(statusPaths({ HOME: '/home/a', JUNO_STATE: '' }), [macDir + '/status.json', xdgDir + '/status.json'])
assert.deepEqual(statusPaths({ HOME: '/home/a' }), [macDir + '/status.json', xdgDir + '/status.json'])
assert.deepEqual(statusPaths({ HOME: '/home/a', XDG_STATE_HOME: '/xdg/' }), [macDir + '/status.json', '/xdg/juno/status.json'])
assert.deepEqual(statusPaths({ HOME: '/home/a', XDG_STATE_HOME: 'relative' }), [macDir + '/status.json', xdgDir + '/status.json'])
assert.deepEqual(statusPaths({ JUNO_STATE: '/tmp/state' }), ['/tmp/state/status.json'])
assert.deepEqual(statusPaths({}), [])
// per-session file: <state>/status/<session id>.json, only for a safe id
const SID = '2b1f0c7e-1d2a-4c3b-9e8f-0a1b2c3d4e5f'
assert.deepEqual(sessionStatusPaths({ JUNO_STATE: '/tmp/state/' }, SID), [`/tmp/state/status/${SID}.json`])
assert.deepEqual(sessionStatusPaths({ HOME: '/home/a' }, SID), [`${macDir}/status/${SID}.json`, `${xdgDir}/status/${SID}.json`])
assert.deepEqual(sessionStatusPaths({ HOME: '/home/a' }, '../x'), [])
assert.deepEqual(sessionStatusPaths({ HOME: '/home/a' }, ''), [])
assert.deepEqual(sessionStatusPaths({ HOME: '/home/a' }, undefined), [])
assert.deepEqual(sessionStatusPaths({}, SID), [])
// which status the band shows
const own = { segment_id: SID, ticket: 'ABC-1' }
const ours = { segment_id: SID, ticket: 'ABC-2' }
const theirs = { segment_id: 'other-session', ticket: 'ABC-9' }
assert.deepEqual(pickStatus(own, theirs, SID), { status: own, mine: true })
assert.deepEqual(pickStatus(null, theirs, SID), { status: null, mine: false })
assert.deepEqual(pickStatus(null, ours, SID), { status: ours, mine: true })
assert.deepEqual(pickStatus(null, null, SID), { status: null, mine: false })
assert.deepEqual(pickStatus(null, theirs, undefined), { status: theirs, mine: false })
assert.deepEqual(pickStatus(own, theirs, '../x'), { status: theirs, mine: false })
assert.ok(L1(m({ ...pickStatus(null, theirs, SID) }), { cols: 100 }).startsWith(' juno │ idle'))
assert.ok(!L1(m({ ...pickStatus(null, theirs, undefined) }), { cols: 100 }).includes('ABC-9'))
assert.ok(L1(m({ ...pickStatus(own, theirs, SID) }), { cols: 100 }).startsWith(' juno │ ABC-1 · card ✓'))
// readStatus against a fake $: own file first, else status.json only when it names this session
const fakeFs = (files, sid, mtimeMs = now, envVars = { HOME: '/h', JUNO_STATE: '/st' }) => ({
  env: { get: async (k) => envVars[k] },
  session: { id: async () => { if (sid instanceof Error) throw sid; return sid } },
  ui: { log() {} },
  fs: {
    stat: async (p) => { if (!(p in files)) throw new Error('ENOENT: ' + p); return { mtimeMs } },
    read: async (p) => JSON.stringify(files[p]),
  },
})
const ownFile = `/st/status/${SID}.json`
assert.deepEqual(await readStatus(fakeFs({ [ownFile]: own, '/st/status.json': theirs }, SID), now), { status: own, mine: true, sid: SID })
assert.deepEqual(await readStatus(fakeFs({ '/st/status.json': theirs }, SID), now), { status: null, mine: false, sid: SID })
assert.deepEqual(await readStatus(fakeFs({ '/st/status.json': ours }, SID), now), { status: ours, mine: true, sid: SID })
assert.deepEqual((await readStatus(fakeFs({ '/st/status.json': theirs }, new Error('no id')), now)).status, theirs)
assert.equal((await readStatus(fakeFs({ [ownFile]: own }, SID, now - 11 * 60000), now)).status, null)
// without JUNO_STATE the macOS dir is tried first and the XDG dir after it
const noState = { HOME: '/h' }
const macFile = `/h/Library/Application Support/juno/status.json`
const xdgFile = '/h/.local/state/juno/status.json'
assert.deepEqual((await readStatus(fakeFs({ [macFile]: ours }, SID, now, noState), now)).status, ours)
assert.deepEqual((await readStatus(fakeFs({ [xdgFile]: ours }, SID, now, noState), now)).status, ours)
assert.deepEqual((await readStatus(fakeFs({ [macFile]: theirs, [xdgFile]: ours }, SID, now, noState), now)).status, null)
// line 2: what Juno settled itself at this session's start (status.auto)
{
  const L2 = (over, mine = true, o = { cols: 140 }) => plain(formatLine2(m({ status: { ...status, ...over }, mine }), o))
  assert.match(L2({ auto: { n: 3, run: 'auto-1a2b3c4d', kinds: { triggers: 3 } } }), /▸ Juno settled 3 — juno writes --last/)
  assert.match(L2({ auto: { n: 3 } }, true, { cols: 140, ascii: true }), /> Juno settled 3 -- juno writes --last/)
  const item = formatLine2(m({ status: { ...status, auto: { n: 3 } } }), { cols: 140 }).find((s) => /Juno settled/.test(s.t))
  assert.equal(item.c, 'green')
  for (const auto of [undefined, null, {}, { n: 0 }, { n: 'x' }, { n: -1 }]) assert.equal(L2({ auto }), '', JSON.stringify(auto))
  assert.equal(L2({ auto: { n: 3 } }, false), '')
}
console.log('ok')
