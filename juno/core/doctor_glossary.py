"""Doctor check: the user's glossary.md (#105). Lines search cannot use (unparsed, a single
term), a term in two groups (search adds both groups for it) and a file past the read limit.
Silent when the file is absent or holds no group line."""

from juno.core import userglossary

Check = tuple[str, str, str]
SHOWN = 5


def lines_text(numbers: list[int]) -> str:
    more = f", and {len(numbers) - SHOWN} more" if len(numbers) > SHOWN else ""
    return ", ".join(str(n) for n in numbers[:SHOWN]) + more


def checks(found: userglossary.Glossary) -> list[Check]:
    out: list[Check] = []
    unparsed = [ln.number for ln in found.lines if ln.problem == userglossary.UNPARSED]
    single = [ln.number for ln in found.lines if ln.problem == userglossary.SINGLE]
    shared = {
        key: [found.lines[at].number for _, at in where]
        for key, where in found.index.items()
        if len({at for _, at in where}) > 1
    }
    if unparsed:
        plural = "s" if len(unparsed) > 1 else ""
        out.append(
            (
                "WARN",
                "glossary",
                f"glossary.md: {len(unparsed)} line{plural} cannot be parsed (line "
                f"{lines_text(unparsed)}): a group is `- a = b = c`, no term empty or over "
                f"{userglossary.TERM_MAX} characters; correct it, or drop it with "
                "`juno glossary remove <line> --evidence E`",
            )
        )
    if single:
        plural = "s" if len(single) > 1 else ""
        out.append(
            (
                "WARN",
                "glossary",
                f"glossary.md: {len(single)} group{plural} with a single term (line "
                f"{lines_text(single)}) add nothing to search; give it a synonym, or drop it "
                "with `juno glossary remove <line> --evidence E`",
            )
        )
    if shared:
        shown = [f'"{key}" (lines {lines_text(lines)})' for key, lines in shared.items()]
        more = f", and {len(shown) - SHOWN} more" if len(shown) > SHOWN else ""
        plural = "s sit" if len(shown) > 1 else " sits"
        out.append(
            (
                "WARN",
                "glossary",
                f"glossary.md: {len(shown)} term{plural} in two or more groups: "
                f"{', '.join(shown[:SHOWN])}{more}; search adds every group of such a term, so "
                "keep one line: `juno glossary remove <line> --evidence E`, then add its other "
                "terms to the line you keep",
            )
        )
    if found.over:
        out.append(
            (
                "WARN",
                "glossary",
                f"glossary.md is over its read limit ({userglossary.MAX_LINES} lines, "
                f"{userglossary.MAX_BYTES // 1024} KiB): what comes after it is not read; "
                "shorten the file",
            )
        )
    groups = len(found.group_lines())
    if not out and groups:
        out.append(("PASS", "glossary", f"glossary.md: {groups} synonym groups"))
    return out
