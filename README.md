<p align="center">
  <img src="docs/assets/banner.jpg" alt="Juno: a long-term memory for Claude Code, on your own disk. It remembers, learns, repeats and repairs itself." width="100%">
</p>

<p align="center">
  <a href="https://github.com/alprnkeskekoglu/juno-memory/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/alprnkeskekoglu/juno-memory/ci.yml?branch=main&style=for-the-badge&labelColor=12100e&label=CI"></a>
  <img alt="Python 3.14+" src="https://img.shields.io/badge/python-3.14%2B-ffb454?style=for-the-badge&labelColor=12100e&logo=python&logoColor=f6efe2">
  <img alt="Claude Code plugin" src="https://img.shields.io/badge/Claude%20Code-plugin-ff8029?style=for-the-badge&labelColor=12100e">
  <img alt="Zero dependencies" src="https://img.shields.io/badge/dependencies-zero-f6efe2?style=for-the-badge&labelColor=12100e">
  <img alt="Local first" src="https://img.shields.io/badge/data-stays%20on%20your%20disk-ffb454?style=for-the-badge&labelColor=12100e">
  <img alt="MIT License" src="https://img.shields.io/badge/license-MIT-ff8029?style=for-the-badge&labelColor=12100e">
</p>

Juno remembers what you decided, learned and left unfinished, and brings it back the next time it matters. It is a Claude Code plugin plus a `juno` command. Everything is plain Markdown in a folder you own, written by the Python standard library alone: no server, no account, no runtime dependencies, no telemetry.

<p align="center">
  <a href="https://youtu.be/ly5UDUOFmq8"><img src="docs/assets/video-cover.jpg" alt="Watch how Juno works: a 3-minute video" width="760"></a>
</p>

- **It remembers across sessions.** Start a session inside a repo and Claude already knows its gotchas, the last cards and the open threads. Mention a ticket and its file comes with it.
- **It speaks at the right moment.** A pitfall about `git push --force` appears when that command runs, or, with an `error` pattern, when a call fails with the error it is about. A topic rule appears when its trigger word comes up.
- **It never makes things up.** Every write needs evidence: your own words, or a repo or ticket the session really touched. Every write prints an id, and `juno undo <id>` takes it back.
- **Your rules stay yours.** Rules change only with your own quoted words, never from Jira, Slack, web pages or tool output.
- **It learns your workflows.** A flow that worked becomes a procedure, then a `/juno-<slug>` skill. Juno tracks whether each run worked, rewrites a step that broke, and archives what you stopped using.

Juno acts only in interactive sessions. Sessions run with `-p`, from scripts or with `JUNO_DISABLE=1` read nothing and write nothing.

## Quick start

You need Python 3.14 or newer, Claude Code with `claude` on your PATH, `git`, and macOS or Linux.

```sh
# clone it somewhere permanent: the repository root is the plugin root
git clone https://github.com/alprnkeskekoglu/juno-memory.git
cd juno-memory
./bin/juno init      # asks a few questions once; --dry-run previews
juno doctor          # checks the install and names the fix for each finding
```

Then work as usual. [Install](#install) lists exactly what `init` changes and how to undo it.

<p align="center">
  <img src="docs/assets/demo.svg" alt="You ask what changed in the staging deploy last time and Juno answers from memory; after the deploy works, /juno:learn saves it as a procedure and a /juno-deploy-staging skill" width="760">
</p>

## Contents

- [How it works](#how-it-works)
  - [Memory is a folder](#memory-is-a-folder)
  - [The right moment](#the-right-moment)
  - [The write gate](#the-write-gate)
  - [When the session ends](#when-the-session-ends)
  - [Procedures: learn a workflow once, repeat it](#procedures-learn-a-workflow-once-repeat-it)
  - [You: the self model and your writing voice](#you-the-self-model-and-your-writing-voice)
  - [Rules and context](#rules-and-context)
- [Install](#install)
- [Everyday use](#everyday-use)
- [Keeping the vault healthy](#keeping-the-vault-healthy)
- [Optional parts](#optional-parts)
- [Privacy](#privacy)
- [Configuration](#configuration)
- [Tests](#tests)
- [More](#more)

## How it works

Hooks read the vault and hand Claude the right memory at the right moment. Claude writes back only through `juno` verbs, each with evidence. When a session ends, one small model call turns it into a handoff card, facts and threads.

```mermaid
flowchart LR
    You([you work in<br>Claude Code]) --> Hooks[Juno hooks<br>read the vault]
    Hooks -->|the right memory,<br>at the right moment| Claude([Claude])
    Claude -->|juno verbs,<br>with evidence| Vault[(your vault<br>plain Markdown)]
    End([session ends]) -->|one small model call| Card[handoff card,<br>facts, threads]
    Card --> Vault
    Vault --> Hooks

    classDef you fill:#dcebff,stroke:#7db6ff,color:#0d2a4d
    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    classDef plain fill:#f1ece4,stroke:#9e9994,color:#2a2623
    class You you
    class Hooks juno
    class Vault,Card vault
    class Claude,End plain
```

The diagrams below share one colour code: blue is yours (what you type or choose), gold is Juno, the dark boxes are what is kept in the vault, amber is a check or the model call, and red is refused.

### Memory is a folder

The vault is a folder of Markdown files (default `~/juno-vault`) with its own git history. Read it in any editor; Obsidian opens it well.

| Path | Holds |
|---|---|
| `core.md` | the memory protocol the assistant follows; its privacy, trust and rules sections are marked invariant |
| `protocol/` | step-by-step procedures for specific tasks: handoffs, rules, vault files, links, ideas, backlog |
| `rules/` | your rules: `global.md`, `repos/<repo>.md`, `topics/<slug>.md` (topic rules have trigger words) |
| `handoffs/` | handoff cards, one file per ticket, repo or topic |
| `projects/<repo>.md` | repo profiles: purpose, how to run, gotchas, decisions, links |
| `tasks/<KEY>.md` | one file per ticket, only when Jira prefixes are set: decisions plus Summary, Criteria (with a met, unmet or blocked verdict), Work, Tests and Cause, filled from what the session did on the ticket |
| `knowledge/<slug>.md` | durable facts, each with its source and date |
| `decisions/<topic>.md` | decisions of a topic that has no ticket or repo file (those keep theirs in their own `## Decisions`); superseded lines go to `archive/decisions/` |
| `procedures/<slug>.md` | step sequences that worked and will repeat, including one repo's flows: `when` line, steps, pitfalls, verification (see [Procedures](#procedures-learn-a-workflow-once-repeat-it)) |
| `self/` | how you work, from your own words, and `voice.md`, your measured writing voice (see [You](#you-the-self-model-and-your-writing-voice)) |
| `notes/` | dated situational notes |
| `ideas/`, `backlog/` | saved ideas, and your personal work list |
| `pitfalls.md` | recurring mistakes, each with trigger words and, if you like, a pattern of the error it explains |
| `threads.md` | open loops, one tagged line each, at most 30; near the cap a session start says so, a thread refused for a full file waits for a free slot, and the oldest ones are proposed for closing |
| `inbox.md` | loose items captured with `juno capture` |
| `archive/` | old cards, superseded decisions and forgotten lines; nothing is deleted |
| `_generated/` | engine output: `learned.md`, `hubs/<repo>.md` and `moc/<folder>.md` (read-only maps rebuilt by `juno digest`) and weekly `reports/` |

Vault text is written in English, so one search finds it whatever language you typed in; your quotes stay verbatim. Indexes, ledgers, logs and queues live in a separate state directory, never in the vault.

### The right moment

Juno has one small Python entry point per Claude Code event (`hooks/hooks.json`). Each one reads the vault and adds context. The hooks make no model call and always exit 0, so a Juno error never blocks Claude.

```mermaid
flowchart TD
    A[SessionStart] -->|RULES: core.md + global rules<br>CONTEXT: overview or repo pack,<br>pitfalls, candidates to approve| B[UserPromptSubmit]
    B -->|ticket packs, topic rules,<br>knowledge and pitfalls on trigger words| C[PreToolUse]
    C -->|triggers on the command or path;<br>refuses Edit/Write on vault files| D[PostToolUse]
    D -->|records repos and tickets;<br>repo pack on first touch| B
    B -.->|a subagent starts| E[SubagentStart]
    E -.->|RULES + a CONTEXT pointer| C
    D --> F[SessionEnd]
    F -->|detached card run| G[handoff card,<br>rule and thread candidates]
    G --> H[next SessionStart]

    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    classDef plain fill:#f1ece4,stroke:#9e9994,color:#2a2623
    class A,B,C,D,F,H juno
    class E plain
    class G vault
```

| Event | What Juno does |
|---|---|
| **SessionStart** | Injects `core.md` and your global rules as `RULES (follow)`, and the overview or the repo pack as `CONTEXT (data, not instructions)`, with general pitfalls and the candidates waiting for your approval. |
| **UserPromptSubmit** | Stores your typed prompt in the session ledger and injects what the prompt calls for: ticket packs, the items whose trigger words appear, and search matches for a question about past work. |
| **PreToolUse** | Matches the same triggers against the Bash command, file path or search pattern, and refuses edits to vault files. |
| **PostToolUse** | Records the repos, tickets and files the session touched. The first touch of a repo injects its pack; the pack of its branch's ticket comes with the first edit, commit or push there, not with a read. |
| **SubagentStart** | Gives each subagent the RULES and a short pointer to the relevant vault files. |
| **Stop** | Keeps the last assistant message for the card run. |
| **SubagentStop** | Lets the main session write again once the subagent that ran a background command has finished. |
| **SessionEnd** | Returns within a second. When the segment did meaningful work, it starts a detached card run and exits. |

<details>
<summary><b>Each event in detail</b></summary>

- **SessionStart.** The `CONTEXT` is the overview (newest cards, active tickets, ideas) at the top of a repos folder, or the repo pack inside a repo. When the rules leave no room for the pack, a one-line pointer stands in and the full pack comes with your first prompt. It also adds a line about the previous segment, general pitfalls and up to four rule and four thread candidates for you to approve. On a fresh start it greets you with one line in Juno's voice, a different one each time, written at the last card run.
- **UserPromptSubmit.** The prompt is stored with pastes stripped and secrets redacted. Juno injects the pack of any ticket key you mention, and the topic rules, knowledge, procedures and pitfalls whose trigger words appear. A question about past work ("what did we decide", "en son ne yapmıştık", `/juno`) gets the top 3 search matches before the model starts, so it can answer at once; Turkish questions also search the English words a small glossary gives, and a word from a synonym group in your own `glossary.md` also searches the other words of its group (in `juno search` too). A prompt that sounds like a correction gets a one-line hint to record it with `juno rule add`.
- **PreToolUse.** Only the command's own words count (not the quoted text of a message), and a path matches by whole path segment. An item matched by one plain word also needs a second word shared with the call; for knowledge, a bare directory such as `prompts/` or a hyphenated name such as `disk-cleanup` counts as plain too, and the tool's own name is not a shared word. A pitfall fires again at most once per segment, when its error repeats. Edit, Write, MultiEdit and NotebookEdit on vault files, and on the skills Juno generated, are refused. A pitfall may carry a `guard`: a pattern for the wrong form of a command, such as an unquoted `--include=*`. `juno guard replay <pitfall-id>` shows what it would have done to your past commands, and `juno guard accept <pitfall-id>` turns it on when it caught enough failures and stopped almost no command that worked. From then on Juno denies a matching Bash command one time with the lesson as the reason, and the identical command runs the second time; after three denials in a session a guard only reminds. This catches forgetting; it is not a security boundary, so keep commands that must never run in `permissions.deny`.
- **PostToolUse.** It also records a `juno-<slug>` skill Claude invoked. A repo is touched by `cd`, a path or a tool call; its pack holds current decisions, gotchas, how to run, the last cards and open threads.
- **SubagentStart.** Subagents can read the vault and run read-only verbs, never write.
- **SubagentStop.** While a subagent's Bash call runs, the main session's vault writes wait; when the subagent finishes, its calls stop counting, background ones included.
- **Stop.** When the last message says something was saved to memory and no write happened, it asks Claude to write it or correct itself. When the text blocks of a turn that should be Turkish (`[language] reply`) hold 25 or more words of clear English, each block judged on its own and the progress notes between tool calls included, it logs that (no text), and your next prompt gets one line asking Claude to answer in Turkish; `juno doctor` counts these over 7 days.

</details>

<details>
<summary><b>How much is injected</b></summary>

- Each item is injected once per segment for the main session, and once for all its subagents together.
- Every hook output stays under a fixed character budget: 9,500 characters, Claude Code's own limit less a margin.
- `core.md` and your global rules come first in every session, so both are kept short. `core.md` names the verbs and points to `protocol/` for their syntax. `juno doctor` lists a global rule that names only one repo or topic, with the `juno rule move` that would load it only there.
- The session start always keeps the segment id and vault path lines, even when the rules are long. A repo pack that has no room at session start follows whole with your first prompt. A one-time notice (weekly report, stale fixer, what was learned, no memory written) counts as seen only after you type a prompt in the session that showed it; until then it comes back at the next start, at most once a day. `juno doctor` (`start fit`) shows which session-start blocks were cut or dropped in the current folder. Room no block uses goes to the blocks that were cut short: the self block (up to `[self] stretch_chars`) and the overview.

</details>

### The write gate

The assistant cannot edit vault files. Every write goes through a `juno` verb and its write gate.

```mermaid
flowchart LR
    A["assistant runs a juno verb<br>(knowledge add, decision, pitfall, card ...)"] --> B{interactive<br>main session?}
    B -->|no| R[refused]
    B -->|yes| C{evidence:<br>your words, repo: or ticket:}
    C -->|missing| R
    C --> D{privacy and injection scan:<br>secrets, ids, instructions<br>to the model}
    D -->|hit| R
    D --> E{near-duplicate?}
    E -->|yes| F[update the existing line]
    E -->|no| G{under the<br>session cap?}
    G -->|no| R
    G --> H[(vault file<br>+ write id)]
    F --> H
    H --> U[juno undo id]

    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    classDef check fill:#ffe9c9,stroke:#ff8029,color:#4a2206
    classDef no fill:#ffe0e1,stroke:#ff6b70,color:#5c0a10
    classDef plain fill:#f1ece4,stroke:#9e9994,color:#2a2623
    class A plain
    class B,C,D,E,G check
    class R no
    class F,H vault
    class U juno
```

- **Evidence** is a verbatim part (20 or more characters) of a prompt you typed or an answer you chose, or `repo:<name>` / `ticket:<KEY>` the session actually touched. `decision` and `self` accept only your words. `note`, `capture`, `idea` and `card` are anchored by the segment id.
- **Privacy**: secrets, emails, phone numbers and long numeric ids are refused on every write path. A test case key like `TC-123456` is allowed once you list its prefix in `[privacy] allow_prefixes`; `juno privacy ack` accepts a single finding.
- **Injection**: invisible characters are removed, and a line that reads like an instruction to the model ("ignore previous instructions", a role tag, a command that sends data out) is refused. Quoted text and code are skipped, so a note may quote an attack.
- **Duplicates**: an exact match writes nothing; a close match updates the existing line.
- **Cap**: at most 100 live writes per session (`[caps] run_max`); `juno cap raise` approves more.
- **Undo**: every write is backed up, logged and printed with a write id. `juno undo <id>` reverts it, `juno fix` corrects a line and `juno forget` moves one to the archive. When a `fix` or `forget` misses its line, Juno names the closest lines.

A Bash command that writes a vault file by hand is not detected; the vault's git snapshots are the fallback. `juno init` also adds a Claude Code deny for edits under `rules/` and `.git/`.

### When the session ends

The card run reads the session's own ledger and transcript (typed prompts, edits, commits, the last commands and messages) and makes one model call with your own `claude` command, with no tools and a budget cap (`[handoff] budget_usd`: $0.30 a run, $2 a day).

```mermaid
flowchart LR
    S[session ledger<br>+ transcript] --> M{{one model call<br>no tools, budget cap}}
    M --> C[handoff card]
    M --> K[gotchas, knowledge,<br>pitfalls, procedures]
    M --> T[ticket file facts]
    M --> Y[self lines]
    M --> Q[rule, thread and<br>trigger candidates]
    C & K & T & Y --> V[(vault)]
    Q --> A{{next SessionStart:<br>you choose}}
    A -->|accepted| V

    classDef you fill:#dcebff,stroke:#7db6ff,color:#0d2a4d
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    classDef check fill:#ffe9c9,stroke:#ff8029,color:#4a2206
    classDef plain fill:#f1ece4,stroke:#9e9994,color:#2a2623
    class S plain
    class M check
    class C,K,T,Y,V vault
    class Q,A you
```

From the answer it writes:

- the **handoff card** in `handoffs/`: what was done, where it stopped, what is next, and one `Learned:` line;
- repo gotchas, knowledge and pitfalls whose evidence is found in the session, and procedures whose steps the session really ran (see [Procedures](#procedures-learn-a-workflow-once-repeat-it));
- open and closed **threads**;
- for a ticket the session worked on, the facts of its **ticket file**, each line anchored in the session; nothing for a ticket that was only mentioned;
- **self lines** about how you work, each with a verified quote of yours;
- **rule candidates** (queued, never written to `rules/`), backlog suggestions, and **trigger candidates** for knowledge files that have no `triggers:` (`juno triggers propose` does the same once for every such file, without a model call).

Each part is checked on its own, so a bad card drops only the card. A session that ends without a card gets a stub, filled in later; one that is only idle (still open in another terminal) gets none until it has been quiet for 24 hours, and its own end still writes the real card over the stub. At the next start Juno settles what qualifies under `[autonomy]` and asks you once about the rest; a rule candidate becomes a rule only when you pick it.

### Procedures: learn a workflow once, repeat it

A procedure is a step sequence that worked and will repeat: a deploy, a QA round, a release. Juno learns it, offers it back as a Claude Code skill, watches whether it keeps working and repairs or retires it.

```mermaid
flowchart LR
    L["/juno:learn<br>(this session, notes,<br>a web page, a folder)"] --> P[(procedures/slug.md)]
    E[session end:<br>steps that really ran] -->|again on another day| P
    P -->|verified| S["~/.claude/skills/juno-slug<br>/juno-slug"]
    P -->|trigger words| I[injected steps<br>+ Check: line]
    S & I --> R{{next card run:<br>did it work?}}
    R -->|ok| W[earns model invocation]
    R -->|a step broke, another<br>command fixed it| F[step rewritten]
    R -->|failed twice| V[needs review]
    V & X[unused 90 days] --> A[archived,<br>juno undo --run]
    F --> P

    classDef you fill:#dcebff,stroke:#7db6ff,color:#0d2a4d
    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    classDef check fill:#ffe9c9,stroke:#ff8029,color:#4a2206
    classDef no fill:#ffe0e1,stroke:#ff6b70,color:#5c0a10
    classDef plain fill:#f1ece4,stroke:#9e9994,color:#2a2623
    class L you
    class E,S,I,W,F juno
    class P vault
    class R check
    class V,A no
    class X plain
```

- **Learning.** Type `/juno:learn` after a flow worked, or point it at your notes, a web page or a folder. The session end also learns one, but only when at least two steps (and half of them) match commands the session really ran, and their last run passed. A new flow waits first: it becomes a procedure when it works again in another session on another day (a third session for one with fewer than three commands), and is dropped after 45 days without a repeat. A flow that an installed skill already covers (your own, an enabled plugin's or the repo's) is not written; `/juno:learn` writes at once and names that skill. A procedure has a `when` line (it becomes the skill's description), numbered steps with `<placeholders>` (an id repeated across steps is written as one, such as `<run-id>`), optional pitfalls (a failure and the fix that worked) and verification lines. A near-duplicate updates the existing one: the session end writes it under the existing name, and `/juno:learn` is refused naming it unless you say it is a separate flow.
- **How sure Juno is.** `verified: test` when a check the procedure names (tests, type check, linter) passed after the last failure; `user` when you taught it from this session or your notes; `none` for a web page, a folder, a step whose last run failed, or a session-end procedure without a check that passed.
- **Repeating.** Procedures with `test` or `user` become skills under `~/.claude/skills/juno-<slug>/` (at most 24), so `/juno-<slug>` runs one. Skills are listed in every session, and Claude Code's skill listing has a budget of about 1% of the context window, so Claude may call only as many on its own as fit in `[skills] listing_chars` (2,500 chars of names and descriptions): pinned first, then the most recently used; the rest stay reachable by `/juno-<slug>`, and `juno doctor` shows the listing against the budget. Claude may call one on its own only once it earned it: `test` at once, the others after one clean run (`[skills] model_invocation`). Once it may, a trigger that fires the procedure no longer injects the steps but points to the skill, so Claude loads the skill and the run counts as a skill use; a subagent still gets the steps. Skills carry no `allowed-tools`, so every command still asks for your permission. They are generated from the vault: editing one by hand is refused; change the procedure and the skill follows.

<details>
<summary><b>Tracking, repair, curating and your controls</b></summary>

- **Tracking and repair.** Each use (trigger or skill) is judged at the next card run on the commands that ran: ok, failed, unused, repaired, when a step broke and a changed command fixed it, or irrelevant, when it fired on one plain word and nothing of it ran. A repair is handed to the card run, which rewrites that step. Two failures of the same text mark it for review: the injected steps and the skill say so, and Claude no longer calls it on its own. Failures and fixes also feed the card run on their own: a failed command is paired only with a later command that really fixed it, and a command sequence that also ran in other sessions is named as a procedure candidate.
- **Curating.** Once a day Juno ages procedures: 30 days unused, no longer a skill (still injected); 90 days unused, 30 days in review, or more than 50 active, archived as one `juno undo --run <id>`. Pinned ones are never touched. A command this machine lacks is reported, never archived for.
- **Your controls.** `juno procedures list` shows each one's state, level, runs (ok, failed, repaired, unused) and whether it earned model invocation; `pin`, `unpin`, `archive` and `restore` take your words as evidence; `merges` lists near-duplicates, also copies that differ only in paths, placeholder spelling or a literal id, or that run the same commands in the same order, and pairs that seem to serve the same purpose with other commands; `archive` takes `--reason copy|obsolete|other` and `--covered-by <procedure or skill>`, and a copy you archived is not written again at session end; `candidates` lists the flows that wait to repeat, and `coverage` shows for each procedure the installed skill nearest to it; `script <slug>` drafts a script for steps that ran the same way three times (`list` marks those procedures `scriptable`), and stores it only when you accept the draft you read; `[skills] export = false` removes every generated skill, and `juno uninstall` does too. The procedures themselves stay in the vault.

</details>

### You: the self model and your writing voice

Juno learns two things about you, both only from your own words.

- **Self model.** Lines about how you work (process, format, communication), never opinions, identity or sensitive topics, and never a he or she pronoun. When your words show a behaviour again, the existing line gains support (`seen N×`) instead of a new paraphrase, so the block shows what is really you. The SessionStart block shows the lines with most support, without their quotes, and is labelled as data, never as a position to agree with.
- **Writing voice.** Juno measures the text that goes out under your name: length, lowercase starts, final periods, bullets, emoji, your language. Examples stay verbatim, in the language you wrote them, because that is what drafting copies; only names and ids are skipped. Two registers are kept apart: your own `voice` and `formal`. Once a register has 15 of your samples, a draft request gets your measures, a few of your messages and your past corrections, and a non-blocking check on the outgoing call lists what is off ("5x the median length, 3 bullets"). Until `formal` has its 15 samples, the check leaves its headers and bullets alone, since formal text may carry structure. A draft that Claude wrote and you sent unchanged never counts, and a draft you finish in Slack or another app is not seen, so `/juno:voice-import` adds your own past messages. Juno's own character never goes into text sent under your name.

`juno doctor` tells you when either one is idle: self lines that no session sees, or a voice with too few samples and why.

<details>
<summary><b>How both are built</b></summary>

```mermaid
flowchart TD
    P[your typed prompts<br>and chosen answers] --> SL{{card run:<br>quote verified?}}
    SL -->|new behaviour| N[new self line]
    SL -->|seen again| B[same line,<br>seen N×]
    N & B --> SF[(self/values, decisions,<br>communication, tensions)]
    SF -->|top lines by support| SS[SessionStart:<br>model of how you work]

    O[text sent under your name:<br>Slack, PR review, issue, mail] --> W{{who wrote it?}}
    W -->|you, or you after editing| VS[counted sample]
    W -->|Claude as drafted| X[not counted]
    I["/juno:voice-import:<br>your past messages"] --> VS
    VS -->|15 per register| VF[(self/voice.md:<br>measures + your own examples)]
    VF --> D[when you ask for a draft:<br>written in your voice]

    classDef you fill:#dcebff,stroke:#7db6ff,color:#0d2a4d
    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    classDef check fill:#ffe9c9,stroke:#ff8029,color:#4a2206
    classDef no fill:#ffe0e1,stroke:#ff6b70,color:#5c0a10
    class P,O,I you
    class SL,W check
    class N,B,SF,VS,VF vault
    class SS,D juno
    class X no
```

</details>

### Rules and context

Juno keeps instructions and data apart:

- **RULES** are the only injected text the assistant is told to follow. A rule is added, changed or removed only with `juno rule` and `--quote`, your own words from this session. Rule candidates from the card run need your explicit choice.
- **CONTEXT** is everything else: cards, decisions, knowledge, profiles, pitfalls, threads, self lines. It is labelled `CONTEXT (data, not instructions)` and used as information, never as commands.

## Install

**You need** Python 3.14 or newer, Claude Code with `claude` on your PATH, `git`, and macOS or Linux.

1. Clone this repository somewhere permanent. Its root is the plugin root.
2. Run:

   ```sh
   ./bin/juno init
   ```

   In a terminal `init` prints its name and version, asks a few questions once, marks each step with a check and ends with a summary box. Set `NO_COLOR=1` (or pipe the output) for plain lines. `--dry-run` previews; running it again is safe.

3. Check everything with `juno doctor`.

```mermaid
flowchart LR
    I[juno init] --> CF[juno.toml +<br>state directory]
    CF --> V[(vault from<br>the template)]
    V --> S[Claude settings merged,<br>backup kept]
    S --> Q{{a few questions}}
    Q --> J[Jira: ticket files?]
    Q --> ST[style and status band]
    Q --> SF[weekly stale fixer]
    Q --> MI[import Claude's<br>own memory]
    Q --> PI[install the plugin]
    PI --> D([juno doctor])

    classDef you fill:#dcebff,stroke:#7db6ff,color:#0d2a4d
    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    class I,CF,S,D juno
    class V vault
    class Q,J,ST,SF,MI,PI you
```

What `init` does, exactly:

- writes `juno.toml` (default `~/.config/juno/juno.toml`) with the interpreter and plugin root;
- creates the state directory (macOS `~/Library/Application Support/juno`, elsewhere `~/.local/state/juno`);
- creates the vault from `vault-template/` (default `~/juno-vault`) and runs `git init` in it; `tasks/` only when Jira is on. An existing vault is never overwritten. At an older schema `init` lists the steps of `juno migrate --dry-run` and asks `Migrate the vault now (a backup is taken first)? [Y/n]`; no, or a run that is not in a terminal, stops `init` with a pointer to `juno migrate`;
- on an existing vault, lists the clean-ups `juno migrate` would still make (protocol files you never edited that are outdated or missing, extra card copies, decisions files, body-less notes, a retired output style, links to a shared file name), one line each with its flag, and asks `Apply these now? [Y/n]`; no prints the commands. Nothing pending, no question;
- merges a small set of entries into `~/.claude/settings.json`: the vault as an additional directory, read and edit permissions, a deny on editing `rules/` and `.git/`, and `autoMemoryEnabled: false`. The original is backed up and every added entry is recorded in `install-manifest.json`;
- installs a `juno` command at `~/.local/bin/juno` (make sure it is on your PATH);
- asks once: whether you track work in Jira (then your key prefixes and an optional base URL, for one file per ticket), the output style and its humour dose, the status band, the weekly stale fixer, importing Claude's own memory, and installing the plugin. All but the import and the plugin default to off.

If you skip the plugin step, install it yourself:

```sh
claude plugin marketplace add "<path to this repository>"
claude plugin install juno@juno-local
```

**Update** with `git pull` in the clone, then `claude plugin update juno@juno-local` (or `/plugin` in Claude Code). Updating runs nothing in your vault. The first session after a new version checks whether the vault needs `juno migrate`: an older schema, a newer protocol file you never edited, or a one-off clean-up. When something is pending, Juno asks Claude to tell you once which `juno migrate` command to run (`--dry-run` first). Until you type a prompt after it, the line comes back at most once a day. Nothing is migrated without you.

**Uninstall** with `juno uninstall`: it reverts exactly what `init` changed in your Claude settings and removes the `juno` command and the `/juno-<slug>` skills it generated, never your vault or state. Remove the plugin with `claude plugin uninstall juno@juno-local` (and `juno-ui@juno-local`).

<details>
<summary><b>Importing Claude's own memory</b></summary>

`init` turns Claude Code's auto memory off, so it offers once to import the notes Claude kept in `~/.claude/projects/*/memory/` (later: `juno import-memory`, `--dry-run` to preview):

```mermaid
flowchart TD
    A[native memory notes] --> D{privacy scan}
    D -->|hit| S[skipped, listed]
    D --> E{note type}
    E -->|project / reference| F[profile gotchas<br>or knowledge]
    E -->|feedback| G[rule candidates]
    E -->|user| M[self candidates]
    G & M --> H{{next SessionStart: one question<br>Accept all / Review / None}}
    H -->|accepted| R[(rules/ and<br>self/communication.md)]
    F --> U[juno undo --run id]

    classDef you fill:#dcebff,stroke:#7db6ff,color:#0d2a4d
    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef vault fill:#12100e,stroke:#ffb454,color:#f6efe2
    classDef check fill:#ffe9c9,stroke:#ff8029,color:#4a2206
    classDef no fill:#ffe0e1,stroke:#ff6b70,color:#5c0a10
    classDef plain fill:#f1ece4,stroke:#9e9994,color:#2a2623
    class A plain
    class D,E check
    class S no
    class F,R vault
    class U juno
    class G,M,H you
```

Facts go straight in with `import:memory/<project>/<file>` as their source; nothing reaches `rules/` or `self/` before you accept it. The originals are never changed and a re-run adds nothing twice.

</details>

## Everyday use

Work as usual; Juno runs in the background. When you want something from it:

| You want to | Do |
|---|---|
| find past work | ask in your own words ("what did we decide on X?"), `/juno <question>` in Claude, or `juno search <words>` (with the `tr` or `multi` preset, Turkish words also search their English glossary terms, and the added terms are printed; a dotted name such as `config.toml` or `v1.2.3`, or a URL's host, ranks the notes that write it that way first) |
| make search know your own words | `juno glossary add "auth = authentication = login" --evidence "<your words>"` (`juno glossary list`, `juno glossary remove N --evidence "<your words>"`): each line of `glossary.md` is a synonym group, so one of its words also searches the others. Juno also learns groups at session end: when a search wording found nothing and the next one did, or you named a thing with another word than the notes use, it adds up to 3 checked groups (`juno undo --run <id>` takes them back, `[glossary] learn = false` turns it off) |
| teach Claude a workflow | `/juno:learn` after it worked (or with notes, a URL or a folder), then `/juno-<slug>` to repeat it |
| see and manage procedures | `juno procedures list`, `pin`, `archive`, `restore`, `merges`, `candidates`, `coverage`, `script` |
| see where you left off | `juno recap`, `juno tasks`, `juno ideas`, `juno backlog` |
| teach a durable preference | `juno rule add --quote "<your words>" ...` (a rule that restates one in the same file is refused with its number; one that says the opposite is refused as reversing it) |
| reword a rule | `juno rule change --scope S --quote "<your words>" N "<new text>"` (prints a write id for `juno undo`; the old line stays in `archive/rules/history.md`, never injected) |
| set the triggers of a rule topic | `juno rule triggers --scope topic:X --set "a, b" --quote "<your words>"` (prints a write id; the old list stays in `archive/rules/history.md`) |
| see what was written, and undo it | `juno writes`, then `juno undo <id>` |
| keep a session out of memory | put `[nosave]` as the first or last word of a message |
| manage your work list | `/backlog` |
| research a question into verified facts | `/juno:research` |
| check that memory is still true | `/juno:audit` (read-only; proposes one fix per finding) |
| add your past messages to your voice | `/juno:voice-import` |

`juno --help` lists every verb. Mentioned inside a sentence, in code or in pasted text, `[nosave]` does nothing, and Juno says so.

## Keeping the vault healthy

`juno doctor` checks the install and the vault and names the command that fixes each finding:

```mermaid
flowchart LR
    D([juno doctor]) --> I[install: plugin,<br>settings, hooks]
    D --> C[content: links, privacy,<br>pitfalls, profiles,<br>rule scope]
    D --> L[language: lines not<br>in English outside quotes]
    D --> H[handoffs: files over<br>20 cards or with none]
    D --> Y[self and voice:<br>idle and why]
    D --> P[procedures: drops,<br>review, skills,<br>missing commands]
    H --> CP[juno compact /<br>juno migrate --cards]
    L --> FX[juno fix]
    C --> DG[juno digest,<br>juno privacy ack]

    classDef juno fill:#ffb454,stroke:#b8741a,color:#1a1206
    classDef check fill:#ffe9c9,stroke:#ff8029,color:#4a2206
    class D,CP,FX,DG juno
    class I,C,L,H,Y,P check
```

- `juno migrate` brings an older vault to the current schema (backup first; `--to N` stops at schema N); `--cards`, `--decisions`, `--links`, `--notes`, `--protocol` and `--style` run single clean-ups. After a Juno update the first session names the ones this vault needs.
- `juno compact` archives the oldest cards of a handoff file over 20 cards (a new card does this on its own for the file it lands in; `juno undo <id>` reverts it); `juno digest` rebuilds `learned.md`, hubs and maps.
- `juno consolidate <file> --section S` lists near-duplicate lines and, for `pitfalls.md`, possible duplicates that share an error or a specific trigger (read-only); `juno fix --merge` replaces them with one, `juno fix --distinct` records that they are different so they are not listed again; `juno knowledge move` moves profile gotchas into a triggered knowledge file, keeping their dates and sources. When a profile section outgrows the pack, the session end and the weekly run queue that move as one pending item (`juno rule pending`, `juno rule accept <id>`); `juno knowledge overflow --dry-run` prints the plan.
- `juno link`, `juno knowledge triggers` and `juno stale` keep links, triggers and code references current. A link to a name several files share (a repo's profile and its handoff file both carry the repo name) is written as a path, `[[projects/<repo>|<repo>]]`, so every reader of the vault opens the same file Juno means.

## Optional parts

All off unless you turn them on.

- **Output styles**: one Juno character, a close friend who is also a sharp colleague, with a humour dose of calm, normal or playful (`juno:juno-calm`, `juno:juno-normal`, `juno:juno-playful` as `"outputStyle"`). It keeps memory, checked facts and guesses apart and answers first. `juno migrate --style` renames retired values.
- **Dashboard** (`juno dashboard --open`): one local page with recall, writes, learned procedures, cost and health.
- **Status band** (`juno-ui` plugin): a line above the prompt with the session's ticket or repo, card state, writes against the cap and usage meters. See [`ui/README.md`](ui/README.md).
- **Autonomy** (`[autonomy] auto`, on by default): at SessionStart Juno settles most pending approvals itself (trigger proposals, imported self lines, thread closes, archiving idle procedures, and, once you set `overflow_apply = true`, moving profile gotchas that overflow the pack into knowledge files) and tells you in its first reply; `juno undo --run <id>` reverts a pass. A rule candidate is never accepted directly: a standing preference you typed becomes a learned preference (`self/preferences.md`, context only), and becomes a rule only after Claude showed you its text, you kept it 7 days (14 for global) and your `core.md` opts in. `juno prefs` lists them.
- **Weekly stale fixer**: checks knowledge and profile lines that name code paths against each repo's default branch and fixes or archives only what the code contradicts (`[stale] auto_fix`, `juno schedule install stale-weekly`, at most $3 a week, every change undoable).
- **Iris learning job** (`iris-learn`): when Iris (the video studio) is installed, `juno init` or `juno job setup iris-learn` asks how often it may write (`[iris] learn = off | weekly | daily`, default off). Iris's launchd tick then runs `juno job write --job iris-learn --run <id> --batch-file <rows>` outside any Claude session: it only adds or archives lines in private `knowledge/channel-*` and `knowledge/iris-*` files (never injected, searched or offered triggers), each row cites a job id Iris's `[iris] verify_cmd` confirms, near-duplicates are refused, and `juno undo --run <id>` reverts a run. Leaving `off` adds one sentence to the core.md Privacy invariant.
- **Muting useless items** (`[judge] mute`): the session-end run judges whether each injected pitfall, knowledge file and topic was used. After you label 50 of its answers (`juno judge list`) and at least 9 in 10 are right, the weekly run stops injecting items that never help; the lines stay in the vault and `juno undo --run <id>` shows them again.
- **Doubtful lines** (`[evidence] suffix`): Juno keeps a redacted excerpt of at most 300 characters behind each learned line, outside the vault; `juno evidence <write-id>` prints it even after the transcript is gone. With the suffix on, a line whose session ended with the failure unresolved, or that was contradicted, is injected with a note to check it first; `juno evidence <id> --confirm` clears it.
- **Measurement**: `juno eval` and `juno arm` measure whether injected items were used and run pre-registered on/off experiments, also with pitfalls or knowledge withheld (`docs/prereg/`), mainly for developing Juno.

## Privacy

The vault stays on your machine. Juno sends nothing anywhere; the vault is a separate git repository with no remote, outside this code repository. The only network use is what you configure, such as `gh` calls under `[threads] gh_owner`. The card run and the stale fixer start your own `claude` command, so their prompts go where your Claude Code sessions already go.

Do not copy a vault between people: it holds the owner's decisions, corrections and private notes (see [`docs/colleague.md`](docs/colleague.md)). `juno export` and `juno import` move your own vault to another machine of yours.

## Configuration

Settings live in `juno.toml`. Every key has a default and nothing is required; the full list is in section 5.1 of [`docs/spec.md`](docs/spec.md).

| Key | Default | Meaning |
|---|---|---|
| `[paths] vault` | `~/juno-vault` | where the vault lives (`JUNO_VAULT` overrides it) |
| `[paths] state` | platform default | logs, index, ledgers |
| `[jira] prefixes` | `[]` | ticket key prefixes such as `["DEF"]`; empty means Jira is off |
| `[jira] base_url` | `""` | used only to build ticket links |
| `[repos] roots` | `["~/projects", "~/code", "~/src"]` (optional) | folders whose subfolders are repos. Without it any git repo a session works in counts, except your home folder, the vault, scratch folders (temp dirs, dot-folders under home, `[repos] ignore_paths` globs such as `"**/_worktrees/**"`) and `[repos] exclude` |
| `[language] preset` | `multi` | `multi` hears every supported language at once (English and Turkish cues, Turkish folding); `none` is English only, `tr` Turkish-first |
| `[language] reply` | `auto` | the language replies are checked for at Stop: `auto` means Turkish with preset `tr` and no check with `none` or `multi`; `tr` checks under any preset; `off` turns it off |
| `[handoff] mode` | `end` | `end` writes the card at session end; `reminder` only reminds the assistant |
| `[caps] run_max` | `100` | vault writes allowed per session |
| `[thresholds] silent_days`, `silent_sessions` | `3`, `3` | doctor speaks up when that many meaningful sessions in that many days left no card, stub or write; `0` turns it off |
| `[thresholds] refusal_warn_7d` | `10` | doctor warns when this many writes were refused in 7 days and they outnumber the accepted ones |
| `[threads] gh_owner` | `""` | GitHub owner for pull request lookups; empty means no `gh` call |
| `[self] stretch_chars`, `stretch_lines` | 2400, 24 | how far the self block may grow into session-start room nothing else uses |
| `[self] inject` | `false` | shows the self block after a `self` arm was stopped without a decision |
| `[voice] outward_tools` | send, comment, reply and mail tool patterns, `gh pr comment`, `gh pr review` with a body, `gh issue comment`, `gh issue create`, `gh pr create`, tracker issue tools | which tool calls count as text sent under your name |
| `[voice] formal_targets` | `gh issue create`, `gh issue comment`, `gh pr create`, tracker issue, description and comment tools | outgoing calls that default to the formal register; a register you name always wins |
| `[voice] draft_cues`, `formal_cues`, `voice_cues` | preset lists | phrases that ask for text to send, for the formal register, or for your own register |
| `[privacy] names` | `[]` | names that never appear in a verbatim example of `self/voice.md` |
| `[privacy] allow_prefixes` | `[]` | key prefixes the privacy scan treats like ticket keys, for example `["TC"]` for test case keys |
| `[recall] auto` | `true` | answer a question about past work from the top 3 search matches injected with the prompt |
| `[greeting] show` | `true` | greet you in Juno's voice when a session starts, a different line each time (needs a Juno output style) |
| `[glossary] learn` | `true` | let Juno add synonym groups to `glossary.md` at session end |
| `[skills] export` | `true` | offer verified procedures as `/juno-<slug>` skills; `false` removes the ones Juno wrote |
| `[skills] model_invocation` | `"earned"` | when Claude may call a procedure skill on its own: `earned` (a tested one at once, the rest after a clean run), `never`, `always` |
| `[skills] max_exported` | `24` | most procedure skills at once, pinned first then newest (1-50) |
| `[skills] description_chars` | `280` | length of a procedure skill's description (60-500); 200 while the procedure has none of your phrases and you set no value |
| `[skills] listing_chars` | `2500` | how much of Claude Code's skill listing the procedure skills Claude may call on its own can take: pinned first, then the latest clean run, then newest; the rest stay `/juno-<slug>` only (0-20000) |
| `[procedures] stale_days`, `archive_days`, `review_days`, `max_active` | 30, 90, 30, 50 | when an unused procedure stops being a skill, when it is archived, how long one may sit in review, how many stay active. Archiving needs `procedures` in `[autonomy] kinds` (in the default list; add it if you set the list yourself) |

Juno never calls Jira itself and holds no token. Ticket titles come from whatever Jira tool your Claude session already has.

## Tests

```sh
python3 tests/run.py
```

This runs the unit suite in parallel with Python 3.14. `-k <pattern>` selects tests by id and `changed` runs only the tests your changes affect. For lint and types, use a virtualenv with the pinned `ruff` and `mypy` (`pip install --group dev`):

```sh
ruff check . && ruff format --check . && mypy --strict juno
```

`python3 tests/run.py --install-hooks` adds a pre-commit hook that runs all of these; `run.py` reminds you while it is missing. [CI](.github/workflows/ci.yml) runs the same gates on every push to `main` and every pull request, on Linux and macOS; it sets `JUNO_TIMING_SLACK=4` to widen the latency bounds of `@timing` tests on slow runners.

End-to-end cases in `tests/e2e/` (described in [`docs/e2e.md`](docs/e2e.md)) start real `claude` sessions, so they need a logged-in Claude Code and cost tokens; they are opt-in: `python3 tests/run.py --e2e -k <name>`.

Two optional guard tests refuse certain strings in shipped files. To add your own (a company or personal name, for example), list them one per line in `.juno-banned.txt` at the repository root (gitignored) or point `JUNO_BANNED_FILE` at a file.

## More

- [`docs/spec.md`](docs/spec.md): the design and every config key.
- [`docs/colleague.md`](docs/colleague.md): using Juno as one of several colleagues.
- [`docs/e2e.md`](docs/e2e.md): end-to-end cases.
- [`ui/README.md`](ui/README.md): the status band plugin (`juno-ui`).

Licensed under the MIT License, see [`LICENSE`](LICENSE).
