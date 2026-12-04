# Juno

Juno is one person's local memory for Claude Code. It is a Claude Code plugin plus a `juno` command line tool. Hooks inject what you decided and learned earlier into each new session, and at the end of a session Juno writes a short handoff card into a vault of plain Markdown files on your own disk.

Everything runs locally with the Python standard library. There are no runtime dependencies, no server and no account.

## How it works

Juno has three parts:

- **The vault**: a folder of Markdown files (default `~/juno-vault`) with its own git history. You can read and edit it in any editor; Obsidian opens it well.
- **The hooks**: `hooks/hooks.json` registers one small Python entry point per Claude Code event. Each reads the vault and adds context to the session. The hooks themselves make no model call and always exit 0, so a Juno error never blocks Claude.
- **The `juno` command**: search, recap and lists for you, and the only way the assistant may write the vault.

Juno only acts in interactive sessions. Sessions run with `-p`, from scripts, or with `JUNO_DISABLE=1` get nothing and write nothing.

### The vault

| Path | Holds |
|---|---|
| `core.md` | the memory protocol the assistant follows; its privacy, trust and rules sections are marked invariant |
| `protocol/` | step-by-step procedures for specific tasks: handoffs, rules, vault files, links, ideas, backlog |
| `rules/` | your rules: `global.md`, `repos/<repo>.md`, `topics/<slug>.md` (topic rules have trigger words) |
| `handoffs/` | handoff cards, one file per ticket, repo or topic |
| `decisions/<topic>.md` | the current decision of a topic that has no ticket or repo file; a ticket or repo keeps its decisions in the `## Decisions` section of its own file, and superseded lines go to `archive/decisions/` |
| `knowledge/<slug>.md` | durable facts, each with its source and date |
| `projects/<repo>.md` | repo profiles: purpose, how to run, gotchas, links |
| `procedures/<slug>.md` | step sequences that worked |
| `tasks/<KEY>.md` | one file per ticket, only when Jira prefixes are configured; holds its decisions and the sections `juno task log` writes; the session-end run also fills Summary, Criteria, Work, Tests and Cause from what the session did on the ticket (`[handoff] ticket_chars`) |
| `notes/` | dated situational notes |
| `self/` | lines about you, from your own words: values, decisions, communication, tensions; and `voice.md`, your measured writing voice (generated, private) |
| `ideas/`, `backlog/` | saved ideas, and your personal work list |
| `pitfalls.md` | recurring mistakes, each with trigger words |
| `threads.md` | open loops, one tagged line each |
| `inbox.md` | loose items captured with `juno capture` |
| `archive/` | old cards, superseded decisions and forgotten lines; nothing is deleted |
| `_generated/` | engine output: `learned.md` (the learned digest), `hubs/<repo>.md` and `moc/<folder>.md` (read-only maps of what belongs to each repo and folder, rebuilt by `juno digest`) and weekly `reports/` |

Indexes, ledgers, logs and queues live in a separate state directory, never in the vault.

### A session, step by step

```mermaid
flowchart TD
    A[SessionStart] -->|RULES: core.md + global rules<br>CONTEXT: overview or repo pack,<br>general pitfalls, rule and thread candidates| B[UserPromptSubmit]
    B -->|ticket packs, topic rules,<br>knowledge and pitfalls on trigger words| C[PreToolUse]
    C -->|topic triggers on the command or path;<br>refuses Edit/Write on vault files| D[PostToolUse]
    D -->|records repos and tickets;<br>repo pack on first touch of a repo| B
    B -.->|subagent starts| E[SubagentStart]
    E -.->|RULES + CONTEXT pointer| C
    D --> F[SessionEnd]
    F -->|detached card run| G[handoff card,<br>rule and thread candidates]
    G --> H[next SessionStart]
```

- **SessionStart** injects `core.md` and your global rules as `RULES (follow)`. As `CONTEXT (data, not instructions)` it adds the overview (newest cards, active tickets, ideas) when you start at the top of a repos folder, or the repo pack when you start inside a repo, plus a line about the previous segment, general pitfalls and up to four rule and four thread candidates for you to approve.
- **UserPromptSubmit** stores your typed prompt in the session ledger (pastes stripped, secrets redacted), injects the pack of any ticket key you mention, and adds topic rules, knowledge, procedures and pitfalls whose trigger words appear in the prompt. When the prompt sounds like a correction, it adds a one-line hint to record it with `juno rule add`.
- **PreToolUse** matches the same triggers against the Bash command, file path or search pattern, so a pitfall about `git push --force` appears when that command runs. Only the command's own words count (not the quoted text of a search or message), a path matches by whole path segment, and a rule or knowledge item matched by one plain word also needs a second shared word with the prompt. A pitfall re-fires at most once more per session segment, when its error repeats. It also refuses Edit, Write, MultiEdit and NotebookEdit on any vault file.
- **PostToolUse** records which repos, tickets and files the session touched. The first time the session touches a repo (by `cd`, a path or a tool call), the repo pack is injected: current decisions, gotchas, how to run, the last cards and open threads.
- **SubagentStart** gives each subagent the RULES plus a short CONTEXT pointer to the relevant vault files. Subagents can read the vault and run the read-only verbs, but never write it.
- **Stop** keeps the last assistant message for the card run.
- **Writing voice**: when text goes out under your name (a chat message, a comment, a review), Juno records it with who wrote it (you, you after editing Claude's draft, or Claude as drafted) and your complaints about drafts. At session end it measures your own messages per register (`voice`, `formal`) into the private `self/voice.md`, and once a register has 15 of your samples it injects the measures, a few of your own messages and your corrections when you ask for text to send. A non-blocking check on the outward call lists what is off ("5x the median length, 3 bullets, 2 emoji"). Juno's own character never goes into text sent under your name.
- **SessionEnd** returns within a second. When the segment did meaningful work, it starts a detached child process and exits.

Each item is injected once per segment, and every hook output stays under a fixed character budget.

### The handoff card

The detached card run reads the session's own ledger and transcript (typed prompts, edits, commits, the last commands and messages) and makes one model call with your own `claude` command, with no tools and a budget cap (`[handoff] budget_usd`, $0.30 per run, $2 a day). From the answer it writes:

- the **handoff card** in `handoffs/`: what was done, where it stopped, what is next, and one `Learned:` line;
- repo gotchas, knowledge, pitfalls and procedures whose evidence is found in the session;
- open and closed **threads**;
- for a ticket the session worked on, the facts of its **ticket file** (`tasks/<KEY>.md`: summary, acceptance criteria, work, tests, root cause), each line anchored in the session; nothing is written for a ticket that was only mentioned;
- **rule candidates** (queued, never written to `rules/`) and backlog suggestions;
- **trigger candidates** for a knowledge file the session read by hand that has no `triggers:` (proposed from its title and body, and from the words you typed, with a language preset); they sit in the same queue and reach the file only when you accept them with `juno rule accept` (or `[autonomy]` settles them). `juno triggers propose` does the same once for every knowledge file without `triggers:` (own batch and limit, no model call); nothing is written until you accept or `[autonomy]` settles them at the next start.

Each part is validated on its own, so a bad card drops only the card. A session that ends without a card gets a stub, filled in later. At the next SessionStart Juno first settles the candidates that qualify under `[autonomy]` (see **Autonomy**) and offers the rest once as a multiple-choice question; a rule candidate that is not noted as a learned preference is always offered and becomes a rule only when you pick it (`juno rule accept`); only the ones you pick, or that Juno settled and reported, become closed threads or trigger lines.

### The write path

The assistant cannot edit vault files directly. Every write goes through a `juno` verb and its write gate.

```mermaid
flowchart LR
    A["assistant runs a juno verb<br>(knowledge add, decision, pitfall, card ...)"] --> B{interactive main<br>session?}
    B -->|no| R[refused]
    B -->|yes| C{evidence:<br>your words, repo: or ticket:}
    C -->|missing| R
    C --> D{privacy scan:<br>secrets, emails, phones, ids}
    D -->|hit| R
    D --> E{near-duplicate?}
    E -->|yes| F[update the existing line]
    E -->|no| G{under the<br>session cap?}
    G -->|no| R
    G --> H[vault file + write id]
    F --> H
    H --> U[juno undo id]
```

- **Evidence** is a verbatim part (20 or more characters) of a prompt you typed or an answer you chose, or `repo:<name>` / `ticket:<KEY>` that the session actually touched. `decision` and `self` accept only your words. `note`, `capture`, `idea` and `card` are anchored by the segment id.
- **Privacy**: secrets, emails, phone numbers and long numeric ids are refused on every write path.
- **Duplicates**: an exact match writes nothing; a close match updates the existing line instead of adding a second one.
- **Cap**: at most 100 live writes per session (`[caps] run_max`). You can approve more with `juno cap raise`.
- Every write is backed up, logged and printed with a write id. `juno undo <id>` reverts it; `juno fix` corrects a line, `juno link <note-or-knowledge>.md --link TARGET:REASON --evidence E` adds reasoned links to a note or knowledge file (`juno note`, `juno knowledge add` and `juno decision` take `--link` too; session-end extraction links its knowledge files and cards to the repo profile, ticket file and source handoff on its own, and `juno doctor` names the notes nothing links to). In Obsidian's graph view, the filter `-path:_generated/reports -file:learned -path:archive -path:protocol` hides the reports, learned digest, archived and protocol pages and keeps the generated hubs. `juno knowledge triggers <knowledge/file.md> --set "a, b" --evidence E` sets the file's `triggers:` key (and drops its decided proposal), and `juno forget` moves one to the archive. `juno consolidate <file> --section S` lists near-duplicate lines and, for a profile, the lines the pack cuts now (read-only); `juno knowledge move projects/<repo>.md:a,b --topic T --triggers "x, y" --was F --was F --evidence E` moves Gotchas lines into a triggered knowledge file (one write, one undo); `juno fix --merge <file>:a,b,c ...` replaces them with one line in a single write. `juno privacy ack <file>:<line> --was DIGITS --evidence E` accepts one id finding that is not personal data (a hash of the digits goes to `.privacy-ack.jsonl`; `juno privacy list` shows them, doctor counts them).

Edit and Write on vault files are refused by the PreToolUse hook, and the refusal names the verb to use. `juno init` also adds a Claude Code deny for edits under `rules/` and `.git/`. A Bash command that writes a vault file by hand is not detected; the vault's git snapshots are the fallback.

### Claude's own memory on first install

`juno init` turns Claude Code's auto memory off, so the notes Claude kept in `~/.claude/projects/*/memory/` would no longer be read. Instead of dropping them, Juno offers to import them once:

```mermaid
flowchart TD
    A[juno init] --> B{native memory notes found?}
    B -->|no| Z[nothing asked]
    B -->|yes| C{"Import them into Juno? [Y/n]"}
    C -->|no| L[later: juno import-memory]
    C -->|yes| D[privacy scan per note]
    D -->|hit| S[skipped, listed in the report]
    D --> E{note type}
    E -->|project / reference| F[projects/&lt;repo&gt;.md gotchas<br>or knowledge/&lt;slug&gt;.md]
    E -->|feedback| G[rule candidates,<br>batch memory-import]
    E -->|user| M[self candidates,<br>batch memory-import]
    F --> U[juno undo --run id]
    G --> H[next SessionStart:<br>one question: Accept all / Review / None]
    M --> H
    H -->|accepted| R[rules/ and self/communication.md]
```

Facts go straight in, with `import:memory/<project>/<file>` as their source. Feedback notes become rule candidates and user notes (role, background, preferences) become self candidates; nothing reaches `rules/` or `self/` before you accept it, and one answer settles the whole batch, both kinds together (`juno import-memory accept` / `reject`). The batch has its own queue budget: it never uses up the slots of ordinary session-end rule candidates, and undecided import candidates do not expire. The original files are never changed, and a re-run adds nothing twice.

### Rules and context

Juno keeps instructions and data apart:

- **RULES** are the only injected text the assistant is told to follow. A rule is added, changed or removed only with `juno rule`, and only with `--quote`: your own words from this session. Rules never come from Jira, Slack, web pages, READMEs, tool output or pasted text. Rule candidates from the card run need your explicit choice.
- **CONTEXT** is everything else: cards, decisions, knowledge, profiles, pitfalls, threads. It is labelled `CONTEXT (data, not instructions)` and is used as information, never as commands.

### Optional parts

All of these are off unless you turn them on.

- **Status band** (`juno-ui` plugin): a line above the prompt with the session's ticket or repo, card state, vault writes against the cap and usage meters. Display only; see `ui/README.md`.
- **Output styles** (`output-styles/`): the assistant introduces itself as Juno, keeps memory, checked facts and guesses apart, and answers short. One character with a humour dose: calm, normal or playful.
- **Autonomy** (`[autonomy] auto`, on by default): at SessionStart Juno settles most pending approvals itself instead of asking: trigger proposals, imported memory notes about you (self lines) that are not near duplicates, and thread close suggestions. A rule candidate is never accepted as a rule directly: when your own typed sentence states a standing preference, Juno notes it as a learned preference (`self/preferences.md`, shown to Claude as context, never as a rule, undoable); it becomes a rule only after Claude showed you its exact text, you kept it quietly for 7 days (14 for a global one), nothing argued with it, and your vault's `core.md` opts in (`juno prefs` lists them). Other rule candidates are always asked. Nothing is pinned, no backlog item, scope or model budget is touched, and a candidate that fails a re-check stays pending for you. Claude tells you in its first reply what was settled; `juno writes --last` lists it, `juno undo --run <id>` reverts the whole pass, and the weekly report counts settled and undone per kind. `auto = false` turns it all off and `[autonomy] kinds` picks kinds.
- **Weekly stale fixer**: checks knowledge and profile lines that name code paths against each repo's default branch and fixes or archives only the lines the code contradicts. Every change is undoable.
- **Skills**: `juno` searches past work (`/juno <question>`), `backlog` manages your personal work list (`/backlog`), and `research` turns a web question into verified knowledge lines (`/juno:research`; a researcher agent finds claims, separate verifier agents check each one), and `voice-import` adds your own past messages (chat, code review, sent mail, tracker comments, a file or pasted text) to your writing voice (`/juno:voice-import`; dry run first, undo with `juno voice forget --batch <id>`), and `audit` checks that what your memory says is still true, read-only, and proposes one `juno fix`, `forget` or `undo` per finding for you to approve (`/juno:audit`).
- **Measurement**: `juno eval` and `juno arm` measure whether injected suggestions were used and run pre-registered on/off experiments. They are mainly for developing Juno itself.

## Requirements

- Python 3.14 or newer (`requires-python = ">=3.14"` in `pyproject.toml`). `juno init` looks for a suitable interpreter and records it.
- Claude Code, with the `claude` command on your PATH.
- `git`, for the vault's own snapshot history.
- macOS or Linux. The tests use a POSIX shell.

## Install

1. Clone or unpack this repository somewhere permanent. Its root is the plugin root.
2. Create your vault and wire Juno into Claude Code:

   ```sh
   ./bin/juno init
   ```

   `init` can be run again safely; in a terminal it asks a few optional questions once (status band, output style, Jira, stale fixer, and importing Claude's own memory). Use `./bin/juno init --dry-run` to preview. It does exactly this:

   - writes `juno.toml` (default `~/.config/juno/juno.toml`) with the interpreter and plugin root;
   - creates the state directory (on macOS `~/Library/Application Support/juno`, elsewhere `~/.local/state/juno`);
   - creates an empty vault from `vault-template/` (default `~/juno-vault`) (without `tasks/` unless `[jira] prefixes` is set; the first ticket file creates it) and runs `git init` in it. An existing vault is never overwritten;
   - merges a small set of entries into `~/.claude/settings.json`: the vault as an additional directory, read and edit permissions for it, a deny on editing `rules/` and `.git/`, and `autoMemoryEnabled: false`. The original file is backed up first and every added entry is recorded in `install-manifest.json`;
   - installs a `juno` command at `~/.local/bin/juno`. Make sure that directory is on your PATH.

   When an existing vault has an older schema, `init` stops and points to `juno migrate`. In a terminal it also asks optional questions at the end: the output style, whether you track work in Jira, and the weekly stale fixer (all default to off), and the memory import below (defaults to yes).

   Because `init` turns Claude's own auto memory off, it also looks at `~/.claude/projects/*/memory/`. If Claude had remembered notes there, it asks once `Claude's own memory has N notes in M projects. Import them into Juno? [Y/n]`. Run it later with `juno import-memory` (`--dry-run` to preview). Project and reference notes go straight into the vault; feedback notes only become rule candidates and user notes self candidates (lines for `self/communication.md`), and you approve them all with one question at your next session start. Your original files stay untouched and `juno undo --run <id>` reverts the vault writes.

3. Install the plugin in Claude Code. In a terminal, `init` offers to do it for you (`Install the Claude Code plugin now? [Y/n]`) and runs these commands with a spinner; otherwise it prints them, and they look like this:

   ```sh
   claude plugin marketplace add "<path to this repository>"
   claude plugin install juno@juno-local
   ```

   In a terminal, `init` also asks once whether you track work in Jira. Say yes and give your ticket key prefixes (and, optionally, the base URL) to get a file per ticket (`tasks/<KEY>.md`); say no and Juno works by repo and backlog only. You can set `[jira] prefixes` in `juno.toml` later.

   In a terminal, `init` also asks once whether to show the optional Juno status band (the `juno-ui` plugin); a yes adds `claude plugin install juno-ui@juno-local` to the commands above.

   In a terminal `init` draws a small logo, marks each step with a check, and ends with a summary box of what is on and off and what to do next. Set `NO_COLOR=1` (or pipe the output) for the plain line-per-step output scripts read.

4. Check the result with `juno doctor`.

To remove Juno, run `juno uninstall`. It reverts exactly what `init` changed in your Claude settings (it restores the original bytes when nothing else touched the file, otherwise it removes only the recorded entries), and removes the `juno` command. It never deletes your vault or the state directory. Remove the plugin itself, also when `init` installed it for you, with `claude plugin uninstall juno@juno-local` (and `juno-ui@juno-local`).

## First steps

- Start Claude Code in a project and work as usual. Juno only acts in interactive sessions; sessions run with `-p` or from scripts never read or write the vault.
- Ask `/juno <question>` to search past work, or run `juno search <words>` in a terminal.
- Teach it a durable preference with `juno rule add` (it requires `--quote`, a verbatim part of a prompt you typed). Other useful verbs: `juno writes` (what was written, with the `juno undo <id>` ids), `juno recap`, `juno tasks`, `juno ideas`, `juno backlog`, `juno stale`, `juno triggers propose`. Run `juno --help` for all of them.
- Put `[nosave]` as the first or last word of a message to keep that session out of the vault. Mentioned inside a sentence, in code or in pasted text it does nothing; Juno says so in that turn, and says once when the flag is set.
- Look inside the vault. It is plain Markdown, and Obsidian opens it well.
- Optional, off by default: the Juno output style, which makes the assistant introduce itself as Juno with one friendly, direct character (memory-aware, sources kept apart, answer first, no jokes in serious moments). `juno init` asks once in a terminal for the humour dose (calm, normal or playful), or set `"outputStyle"` to `juno:juno-calm`, `juno:juno-normal` or `juno:juno-playful` in `~/.claude/settings.json` and restart Claude Code. An old `juno:juno`, `juno:juno-witty`, `juno:juno-warm` or `juno:juno-mentor` value is retired: `juno migrate --style` renames it.
- Optional, off by default: a weekly stale fixer. `juno stale --fix --dry-run` shows what it would change in notes that name code paths, checked against each repo's fetched default branch. With `[stale] auto_fix = true` in `juno.toml`, `juno schedule install stale-weekly` runs it on Sundays (`juno init` asks once in a terminal). It calls the model (at most `[stale] run_budget_usd`, $3, a week), changes only lines the code contradicts, and every change is undoable: `juno undo --run <id>`. `juno schedule status` shows the last run, and `juno schedule remove` turns the schedule off. The vault must be at schema 2 or newer (`juno migrate`).

## Privacy

The vault stays on your machine. Juno has no telemetry and sends nothing anywhere; the vault is a separate git repository with no remote, outside this code repository, so no `git add` here can publish your memory. The only network use is what you configure yourself, for example the optional `gh` calls for open pull requests under `[threads] gh_owner`. The session-end card run and the stale fixer start your own `claude` command, so their prompts go where your Claude Code sessions already go.

Do not copy a vault between people: it holds the owner's decisions, corrections and private notes. See `docs/colleague.md`. `juno export` and `juno import` move your own vault to another machine of yours.

## Configuration

Settings live in `juno.toml`. Every key has a default and nothing is required. The full list is in section 5.1 of `docs/spec.md`. The keys you will most likely set:

| Key | Default | Meaning |
|---|---|---|
| `[paths] vault` | `~/juno-vault` | where the vault lives (the `JUNO_VAULT` environment variable overrides it) |
| `[paths] state` | platform default | logs, index, ledgers |
| `[jira] prefixes` | `[]` | ticket key prefixes such as `["DEF"]`. Empty means Jira is off: no ticket detection |
| `[jira] base_url` | `""` | used only to build links to tickets |
| `[repos] roots` | `["~/projects", "~/code", "~/src"]` (optional) | folders whose subfolders are treated as repos (each only when it exists). Without it Juno treats any git repo a session works in as a repo, except your home folder, the vault, scratch folders and `[repos] exclude` names |
| `[thresholds] silent_days`, `silent_sessions` | `3`, `3` | `juno doctor` (and one SessionStart line a week) says so when at least `silent_sessions` meaningful sessions in the last `silent_days` days produced no card run, stub or write; `silent_sessions = 0` turns it off. Edits count toward "meaningful" only when the session ran in a git repo (not your home folder, the vault or a scratch folder) |
| `[thresholds] refusal_warn_7d` | `10` | `juno doctor` warns when this many writes were refused in 7 days and they outnumber the writes that went through |
| `[language] preset` | `multi` | `multi` hears every supported language at once (English and Turkish cues, Turkish folding), since one person often writes in more than one; `none` is English only, `tr` Turkish-first |
| `[threads] gh_owner` | `""` | GitHub owner for pull request lookups. Empty means no `gh` call |
| `[handoff] mode` | `end` | `end` writes the card at session end; `reminder` only reminds the assistant to write one |
| `[caps] run_max` | `100` | vault writes allowed per session |
| `[voice] outward_tools` | generic send, comment, reply and mail tool patterns, `gh pr comment`, `gh pr review` with a body, `gh issue comment`, `gh issue create`, `gh pr create`, tracker issue and description tools | which tool calls count as text sent under your name |
| `[voice] formal_targets` | `gh issue create`, `gh issue comment`, `gh pr create`, tracker issue, description and comment tools | outward calls that default to the formal register when your request names none; everything else defaults to your own voice. A register you name always wins |
| `[voice] draft_cues`, `formal_cues`, `voice_cues` | preset lists | phrases in your prompt that ask for text to send (a register word alone, or "always draft casually", is not a request), for the formal register, and for your own register again |
| `[privacy] names` | `[]` | names that never appear in a verbatim example of `self/voice.md` (any case) |
| `[privacy] allow_prefixes` | `[]` | key prefixes the privacy scan treats like ticket keys, for example `["TC"]` for `TC-123456` test case keys; `juno doctor` names the prefixes its id findings carry |
| `[self] inject` | `false` | shows the self block after a `self` arm was stopped without a decision; `juno doctor` warns when self lines exist but no session sees them |

Juno never calls Jira itself and holds no token. Ticket titles come from whatever Jira tool your Claude session already has.

## Tests

Run the suite with a Python 3.14 interpreter:

```sh
python3 tests/run.py
```

This runs the unit suite in parallel (a few seconds to half a minute). `-k <pattern>` selects tests by id, and `changed` runs only the tests affected by your changes. For lint and type checks use a virtualenv with `ruff` and `mypy`:

```sh
ruff check . && ruff format --check . && mypy --strict juno
```

`python3 tests/run.py --install-hooks` enables a pre-commit hook that runs all of these.

End-to-end cases live in `tests/e2e/` and are described in `docs/e2e.md`. They start real `claude` sessions, so they need Claude Code to be logged in and they cost tokens; they are opt-in: `python3 tests/run.py --e2e -k <name>`. A run updates the result columns of `docs/e2e.md`.

Two optional guard tests refuse certain strings in shipped files. To add your own (a company or personal name, for example), put one per line in a file called `.juno-banned.txt` at the repository root (it is gitignored) or point `JUNO_BANNED_FILE` at one.

## More

- `docs/spec.md`: the design and every config key.
- `docs/colleague.md`: using Juno as one of several colleagues.
- `docs/e2e.md`: end-to-end cases.
- `ui/README.md`: the optional status band plugin (`juno-ui`).

Licensed under the MIT License, see `LICENSE`.
