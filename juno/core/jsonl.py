def rows(raw: bytes | str | None) -> list[str]:
    """The lines of a JSONL file that hold something. Never `splitlines()`: JSON written with
    `ensure_ascii=False`, as Juno and Claude Code write it, keeps U+2028, U+2029 and U+0085 as they
    are, and `splitlines()` tears the row there (it does not do so on bytes)."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw or ""
    return [line for line in text.split("\n") if line.strip()]
