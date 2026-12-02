# Protocol: Links

Part of [[core]].

- Link with Obsidian wikilinks, never in frontmatter or card heading/Repos/Tickets lines. This covers handoff cards, ticket files, repo profiles, ideas, notes, knowledge and threads lines.
- Link a file only when its content is what the entry relies on, with a short reason next to the link, on a `Links:` line as `[[<repo>]] (reason)` (a card link with no reason is dropped; no reasoned link means `Links: -`); never link because a name appears. Candidates: the repo profile (`[[<repo>]]`) and ticket file (`[[<KEY>]]`) the work is about, the handoff file it came from (`[[handoffs/<name>|<name> handoff]]`), and related ideas, notes or knowledge.
- Cards use the `Links:` line; ideas use `## Links`; ticket files, notes and knowledge end with a `Links:` line; repo profiles list their ideas and knowledge under `## Links`; a threads line may link inline.
- Link only files that exist, or the one you are creating.
- Juno adds a few links itself, always with a reason and only to files that exist: a card gets its repo profile and ticket file, and a knowledge file written at session end gets its repo profile and source handoff. `juno decision` takes `--link` like `juno note`. The doctor lists the notes nothing links to; link one with `juno link`.

Links: [[core]], [[ideas]]
