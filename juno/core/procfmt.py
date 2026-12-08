"""The procedure file: front matter and numbered steps.

`origin` says where it was learned (`session`, `notes`, `web <url>`, `folder <path>`) and
`verified` how sure Juno is that it works (`test`, `user`, `none`); both stay out of a file the
card run writes until it knows them. Exported skills (later phases) key off `verified`.
"""

ORIGINS = ("session", "notes", "web", "folder")
VERIFIED = ("test", "user", "none")


def procedure_text(
    title: str,
    day: str,
    sid8: str,
    steps: list[str],
    triggers: list[str],
    repos: list[str],
    origin: str = "",
    verified: str = "",
) -> str:
    fields = {"title": title, "updated": day, "source": sid8}
    if origin:
        fields["origin"] = origin
    if verified:
        fields["verified"] = verified
    if triggers:
        fields["triggers"] = f"[{', '.join(triggers)}]"
    if repos:
        fields["repos"] = f"[{', '.join(repos)}]"
    head = "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + "---\n"
    return head + "\n" + "\n".join(f"{n}. {s}" for n, s in enumerate(steps, 1)) + "\n"
