SESSION = "session"
PRIVACY = "privacy"
EVIDENCE = "evidence"
LENGTH = "length"
FORMAT = "format"
CAP = "cap"
BUSY = "busy"
PATH = "path"
MISSING = "missing"
USAGE = "usage"
CONFLICT = "conflict"
IO = "io"
OTHER = "other"
CODES = (
    SESSION, PRIVACY, EVIDENCE, LENGTH, FORMAT, CAP, BUSY, PATH, MISSING, USAGE, CONFLICT, IO, OTHER
)  # fmt: skip
PRIVACY_KINDS = ("secret", "email", "phone", "id")
CAP_KINDS = ("session", "file", "tag")


class Refused(Exception):
    def __init__(self, message: str = "", code: str = OTHER, kind: str | None = None) -> None:
        super().__init__(message)
        self.code = code if code in CODES else OTHER
        allowed = {PRIVACY: PRIVACY_KINDS, CAP: CAP_KINDS}.get(self.code, ())
        self.kind = kind if kind in allowed else None
