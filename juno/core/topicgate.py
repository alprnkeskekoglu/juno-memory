"""The relevance gate for topic rules, knowledge and procedures (#36, #73, #80): a plain word
alone is not enough, nor for knowledge a bare directory or a hyphenated name of letters."""

from juno.core import rank, topics, trigshape, vaultfmt
from juno.core.view import VaultView

ITEM_CHARS = 6000


def item_text(view: VaultView, entry: topics.Entry) -> str:
    """What the item says: rule texts, or a knowledge or procedure file's title, summary, `when`
    line and body, and its triggers (another language's form of the word counts as a shared
    word)."""
    name, relpath = entry[0], entry[1]
    text = view.read(relpath)
    if name.startswith("topic-"):
        body = " ".join(vaultfmt.rule_texts(text)) + " " + name[len("topic-") :].replace("-", " ")
    else:
        fields, rest = vaultfmt.parse_frontmatter(text)
        heads = [str(fields.get(k) or "") for k in ("title", "summary", "when")]
        body = " ".join([*heads, rest])
    return str(body + " " + " ".join(entry[2]))[:ITEM_CHARS]


def judge(view: VaultView) -> topics.Judge:
    def decide(entry: topics.Entry, found: list[str], haystack: str) -> bool:
        if not all(trigshape.vague(entry[0], t) for t in found):
            return True
        skip = frozenset(word for trigger in found for word in rank.tokens(trigger))
        return rank.related(item_text(view, entry), haystack, skip) >= rank.RELEVANCE_MIN

    return decide
