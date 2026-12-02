SESSION = "session"
PRIVACY = "privacy"
EVIDENCE = "evidence"
LENGTH = "length"
FORMAT = "format"
CAP = "cap"
BUSY = "busy"
PATH = "path"
OTHER = "other"
CODES = (SESSION, PRIVACY, EVIDENCE, LENGTH, FORMAT, CAP, BUSY, PATH, OTHER)
PRIVACY_KINDS = ("secret", "email", "phone", "id")


class Refused(Exception):
    def __init__(self, message: str = "", code: str = OTHER, kind: str | None = None) -> None:
        super().__init__(message)
        self.code = code if code in CODES else OTHER
        self.kind = kind if self.code == PRIVACY and kind in PRIVACY_KINDS else None
