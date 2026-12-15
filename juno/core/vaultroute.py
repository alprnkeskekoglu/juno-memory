HINTS = {
    "handoff": "juno card",
    "knowledge": "juno knowledge add",
    "note": "juno note",
    "decision": "juno decision",
    "project": "juno project",
    "procedure": "juno procedure",
    "pitfalls": "juno pitfall",
    "threads": "juno thread add",
    "idea": "juno idea",
    "inbox": "juno capture",
    "glossary": "juno glossary add / juno glossary remove",
    "self": "juno self",
    "rule": "juno rule",
    "backlog": "juno backlog",
    "task": "juno task set / juno task log / juno decision",
}


def hint_for(kind: str) -> str:
    return HINTS.get(kind, "a juno verb (see core.md)")
