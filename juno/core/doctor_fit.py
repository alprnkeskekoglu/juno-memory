import shlex
from collections.abc import Mapping

from juno.core.vaultfmt import injected_rules, section

Check = tuple[str, str, str]
Cut = tuple[int, bool, bool]
Move = tuple[str, int, int]  # a queued overflow move (#85): candidate id, lines, files


def next_step(name: str, cut: Cut, move: Move | None = None) -> str:
    count, duplicates, ranked = cut
    rel = shlex.quote(f"projects/{name}.md")
    said = f"{count} Gotchas lines do not reach the session"
    said += " (positional estimate, ranked trim is on). " if ranked else ". "
    if move:
        cid, lines, files = move
        return said + (
            f"Juno proposed moving {lines} of them into {files} triggered knowledge files "
            f"(candidate {cid}); after the user approves, `juno rule accept {cid}` moves them"
        )
    if duplicates:
        return said + (
            f"Next: `juno consolidate {rel} --section Gotchas` lists the near-duplicates to merge"
        )
    return said + (
        f"Next: `juno consolidate {rel} --section Gotchas` lists them, then "
        f'`juno knowledge move {rel}:<lines> --topic <slug> --triggers "a, b" '
        "--was <fragment> --evidence E`"
    )


def pack_fit_checks(
    profiles: Mapping[str, str],
    global_text: str,
    pack_chars: int,
    subagent_chars: int,
    cuts: Mapping[str, Cut] | None = None,
    moves: Mapping[str, Move] | None = None,
) -> list[Check]:
    out: list[Check] = []
    for name, text in sorted(profiles.items()):
        for sec in ("Gotchas", "How to run"):
            size = len(section(text, sec))
            if size > pack_chars:
                said = f"projects/{name}.md {sec} is {size} chars but the pack budget is "
                said += f"{pack_chars}; the oldest lines are cut. "
                cut = (cuts or {}).get(name) if sec == "Gotchas" else None
                if cut and cut[0]:
                    said += next_step(name, cut, (moves or {}).get(name))
                else:
                    said += (
                        f"`juno consolidate {shlex.quote(f'projects/{name}.md')} --section {sec}` "
                    )
                    said += "lists lines to fix by hand"
                out.append(("WARN", "pack fit", said))
    size = len(injected_rules(global_text))
    if size > subagent_chars:
        said = f"rules/global.md injects {size} chars but the subagent budget is "
        said += f"{subagent_chars}; subagents see shortened or only the newest rules"
        out.append(("WARN", "pack fit", said))
    return out
