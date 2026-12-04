# juno-ui

Display-only Claude Code mod for Juno. It draws a band above the prompt (the `ui.render` hook on `{ component: 'AbovePrompt' }`, styled `Text` segments in a `Box`) from this session's status file and `$.session.usage()`. It never blocks tools, injects context or writes files, and it runs a process only when the person presses the hook-error item (`juno doctor`) and never otherwise; it does not use `$.ui.status`. Any error shows ` juno │ ?` (dim).

## Status files

The engine writes the same record to `<state>/status/<session id>.json` and to the shared `<state>/status.json` whenever it updates the status (`juno/core/status.py`). The state dir is `$JUNO_STATE` when set. Otherwise the mod tries `~/Library/Application Support/juno` first, then `$XDG_STATE_HOME/juno` (else `~/.local/state/juno`), and uses the first one that holds a fresh file.

The band reads `status/<$.session.id()>.json` and falls back to `status.json` only when its `segment_id` is this session's id (re-read on every poll, so `/clear` and resume switch files). When the mod gets no usable session id it shows `status.json` without the ticket or repo, since that file may be another session's.

Line 1, always:

     juno │ opus 5.5 high · ABC-333333 · card ✓  │  ctx ◑ 43%  5h ◔ 12% 3h51  wk ◑ 58%

With the week running hot (here 68% used at half the window), `wk` turns orange and bold and shows the projected end-of-week usage:

     juno │ opus 5.5 high · ABC-333333 · card ✓  │  ctx ◑ 43%  5h ◔ 12% 3h51  wk ◕ 68% →136%

- Left: the model (`opus 5.5`, `·1M` for a 1M-context id, family only under 60 columns, raw for unknown ids), followed by the main loop's reasoning effort in dim text (`low`, `medium`, `high`, `xhigh` or `max`, taken from the last main-loop `turn.step`, so it is hidden until the first request, for models without effort and under 60 columns; a `/effort` change shows from the next request), then this session's ticket (else repo), then `card ✓` (dim green) or `● dirty` (orange); with `card_auto` true (`[handoff] mode = "end"`, the card is written at session end) no card marker is shown at all. Missing or older than 10 minutes: ` juno │ idle`. The model is re-read on each poll (2 s), so a `/model` change shows within 2 s.
- Writes: line 1 shows no count of this segment's vault writes. Only at the cap (`writes` and `write_cap` in the status record; the cap is `[caps] run_max` plus any `juno cap raise`) line 2 shows `⚠ write cap reached` (red); the engine refreshes the status right after each vault write and each cap raise.
- Right, after a `  │  ` separator and left-aligned: `ctx`, `5h`, `wk`, then any other rate-limit window under its raw name. The meter is one character, a circle that fills: `○` under 10%, `◔` under 37.5%, `◑` under 62.5%, `◕` under 87.5%, `●` above; the number follows it. Both are dim below 50, yellow 50-70, orange 70-90, red from 90 (which also appends `⚠`). `5h` shows its reset countdown. `5h n/a` / `wk n/a` when a window is missing, except that `5h` is not shown at all (no item, no warnings) once a `seven_day` window has been read without a `five_hour` one (a plan with only a weekly limit); before the first reading both stay `n/a`; `ctx` is hidden when absent.
- Weekly warning: `wk` (label orange and bold) and `→<n>%` appear when the 7-day usage is 70% or more, or runs more than 10 points ahead of the elapsed time. `→<n>%` is the linear end-of-week projection, left out until 5% of the window has passed.
- The band shows no session cost, no cache share and no pace number.

Line 2, only when something needs the user, ` ╰ ` then items joined by `  ·  `, in a few words:

1. `⚠ N hook errors` (red; opens `juno doctor`)
2. `⚠ no memory for <days>d` (orange; only while the status record has `silent {days, cause}`, that is while `juno doctor` would warn that the pipeline is silent; opens `juno doctor`)
3. `▸ card stale` (orange; opens the card; not shown when `card_auto` is true)
4. `⚠ write cap reached` (red, at the write cap; opens a pane with `juno cap raise --by N`)

Line 2 is in the user's language: Turkish (`⚠ N hook hatası`, `⚠ <days> gündür kayıt yok`, `▸ kart eski`, `⚠ yazma sınırı doldu`) when the record's `language` (the `[language] preset`) is `tr`, English when it is `none`, and for `multi` or a record without it the language of `LC_ALL`, `LC_CTYPE` or `LANG` (Turkish when it starts with `tr`). A rule just added, a handoff reminder, what Juno settled itself at the start, and a limit at 90% or more (already red on line 1) are not shown.

Pressable items (underlined; Tab or click, then Enter): `● dirty` and `▸ card stale` open the pane `juno-card` with the card file's text (read with `$.fs.read`; a dim line when the file is missing), `⚠ N hook errors` and `⚠ no memory for` open `juno-doctor`, which runs `juno doctor` once per press (never on a poll) and shows its stdout, plus stderr on a non-zero exit, and `⚠ write cap reached` opens `juno-cap`. Each pane has a Dismiss button.

Narrow terminals (width is `bodyColumns` of the band): under 80 columns the reset goes, under 60 the circles and the `5h` item go. Line 2 is cut with `…`.

`JUNO_UI_FINE_BARS=1` opts into a five-cell eighth-block bar instead of the circle (shown from 110 columns). `NO_COLOR` set: no colours. A non-UTF-8 locale, `TERM=dumb` or `JUNO_UI_ASCII=1`: ASCII bars `[###--]` (from 110 columns) and ASCII symbols. `JUNO_UI_DEBUG=1` logs the raw `rateLimits` and the resolved status paths.

## Trial

    claude --plugin-dir <repo>/ui

Check with `/plugin` ("1 mod active · juno-ui"). Offline check: `claude plugin validate <repo>/ui` and `node ui/test/format.test.mjs`.

## Verify first

- The band draws (check the transcript for `ui.render (AbovePrompt) refused: ...` if not), and Text `color` accepts the raw `#ff8c00`.
- `rateLimits` is populated on the plan in use and the `kind` names match (`five_hour`, `seven_day`).
- `$.session.id()` matches the hook payload's `session_id` (the per-session file name), including after `/clear` and resume.
- Shape of `last_rule` in status.json (the line reads `scope` and `text` if it is an object).

## Install

    claude plugin install juno-ui@juno-local

`juno init` offers this once and prints the command.

The marketplace entry is `./ui` in `.claude-plugin/marketplace.json`; it installs apart from the `juno` plugin and needs no settings merge.
