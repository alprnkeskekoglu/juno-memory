from juno.adapters.learnkinds import (
    backlog,
    glossary,
    greetings,
    keys,
    knowledge,
    next,
    pitfalls,
    procedures,
    rules,
    selfmodel,
    threads,
    ticket,
    turns,
)

KINDS = (
    rules,
    knowledge,
    threads,
    pitfalls,
    backlog,
    keys,
    procedures,
    ticket,
    selfmodel,
    turns,
    next,
    greetings,
    glossary,
)
KEYS = tuple(kind.KEY for kind in KINDS)
