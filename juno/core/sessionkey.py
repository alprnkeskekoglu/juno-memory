"""One policy for turning a session id into the names Juno keys its state and cards on.

`key` names the session's state files (ledger, status, card job, topic and agent-call markers):
a safe id (`[A-Za-z0-9_-]`, at most 64 characters: Claude Code's UUIDs, `job-...` identities)
is kept as it is; any other string maps to a stable hash-derived safe key, so a session with an
odd id still gets a ledger. `key` is idempotent, since `ledgerio.ledger_ids` hands file stems
back in as ids.

`seg8` is the 8-character segment id on cards and evidence lines. It is always 8 lowercase hex:
a UUID keeps its first 8 characters (today's value), any other id takes 8 hex of the hash of its
key, so two long ids with the same first 8 characters do not share one card."""

import hashlib
import re

SAFE_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HASHED = "x"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def key(sid: object) -> str | None:
    """The safe file key of a session id, or None when there is no id (not a string, empty)."""
    if not isinstance(sid, str) or not sid:
        return None
    if SAFE_KEY.match(sid):
        return sid
    return HASHED + digest(sid)[:40]


def seg8(sid: object) -> str:
    """The 8 lowercase hex characters that name a session's segment on cards."""
    found = key(sid)
    if found is None:
        return digest(str(sid))[:8]
    if UUID_RE.match(found):
        return found[:8]
    return digest(found)[:8]
