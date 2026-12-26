import base64
import binascii
import json
import re
import unicodedata
from collections.abc import Callable

CHUNK_BYTES = 3000

# A private key with its body: up to the END line, else (a cut or unfinished block) the lines and
# long runs that can be key material. `\n` may be a line break or its two-character escape.
PEM_NL = r"(?:\r?\n|\\r?\\n|\\n)"
PEM_KIND = r"[A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
PRIVATE_KEY = (
    rf"-----BEGIN {PEM_KIND}(?:"
    rf"(?:(?!-----BEGIN)[\s\S]){{0,20000}}?-----END {PEM_KIND}"
    rf"|(?:{PEM_NL}[ \t]*(?:[A-Za-z0-9+/=]+|(?:Proc-Type|DEK-Info|Version|Comment):[^\n\\]*)?"
    rf"(?=[ \t]*[\"']?[ \t]*(?:{PEM_NL}|\Z)))*"
    r"(?:\s+(?:[A-Za-z0-9+/=]{16,}|(?:MI|b3Bl)[A-Za-z0-9+/=]+))*(?:\s+[A-Za-z0-9+/]{2,}={1,2})?)"
)
SECRET_PATTERNS = [
    ("private-key", PRIVATE_KEY),
    ("github", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})"),
    ("aws", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("slack", r"\bxox[abposr]-[A-Za-z0-9-]{10,}|hooks\.slack\.com/services/[A-Za-z0-9/]{20,}"),
    ("stripe", r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"),
    ("google", r"\bAIza[0-9A-Za-z_-]{35}|\bya29\.[0-9A-Za-z_-]{20,}"),
    ("npm", r"\bnpm_[A-Za-z0-9]{36}\b"),
    ("sendgrid", r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    ("bearer", r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"),
    (
        "discord",
        r"discord(?:app)?\.com/api(?:/v[0-9]{1,2})?/webhooks/[0-9]{17,20}/[A-Za-z0-9_-]{60,80}",
    ),
    ("gitlab", r"\bglpat-[A-Za-z0-9_-]{20,}"),
    ("planetscale", r"\bpscale_(?:tkn|pw|oauth)_[A-Za-z0-9_=.-]{32,64}"),
    ("huggingface", r"\bhf_[A-Za-z0-9]{30,}"),
    ("groq", r"\bgsk_[A-Za-z0-9]{40,}"),
    ("xai", r"\bxai-[A-Za-z0-9]{40,}"),
    ("replicate", r"\br8_[A-Za-z0-9]{30,}"),
    ("nvidia", r"\bnvapi-[A-Za-z0-9_-]{40,}"),
    ("dockerhub", r"\bdckr_pat_[A-Za-z0-9_-]{20,}"),
    ("supabase", r"\bsbp_[a-f0-9]{40}\b"),
    ("sk", r"\bsk-[A-Za-z0-9_-]{20,}"),
]
SECRET_RES = [(kind, re.compile(pattern)) for kind, pattern in SECRET_PATTERNS]
SECRET_NAMES = (
    r"api[_-]?key|access[_-]?key|secret[_-]?key|client[_-]?secret|private[_-]?key|auth[_-]?token|"
    r"signing[_-]?key|encryption[_-]?key|master[_-]?key|account[_-]?key|shared[_-]?access[_-]?key|"
    r"secret|token|password|passwd|[sş]ifre|parola(?:s[\u0131i])?"
)
CAMEL_PREFIX = r"(?-i:[a-z][a-z0-9]*(?=[A-Z]))?"
VALUE = r"((?<=\")[^\"\s]+(?=\")|(?<=')[^'\s]+(?=')|(?<=`)[^`\s]+(?=`)|[^\s\"'`,;]+)"
ASSIGN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])("
    + CAMEL_PREFIX
    + r"(?:"
    + SECRET_NAMES
    + r")[\"']?\]?\s*[:=]\s*[\"'`]?)"
    + VALUE
)
SETX_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])((?:setx|set\s+(?:-[A-Za-z]+\s+)*-[A-Za-z]*x[A-Za-z]*)\s+[\"']?"
    r"[A-Za-z0-9_]*(?:" + SECRET_NAMES + r")[\"']?\s+[\"'`]?)" + VALUE
)
FLAG_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])(--(?!no-)(?:[a-z][a-z0-9]*-){0,3}(?:"
    + SECRET_NAMES
    + r")(?![A-Za-z0-9_-])[ \t]+[\"'`]?)(?!-)"
    + VALUE
)
AUTH_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(authorization[\"']?\s*[:=]\s*[\"']?(?:api[_-]?key|token|key)\s+[\"'`]?)"
    + VALUE
)
# `curl -u user:pass` / `--user user:pass`, only after curl: `git push -u origin:main` is no secret
CURL_USER_RE = re.compile(
    r"(\bcurl\b[^\n|;&]*?\s(?:-u|--user)(?:\s+|=)[\"']?[^\s:\"'@]{1,64}:)([^\s\"'@]+)"
)
URL_CREDENTIALS_RE = re.compile(r"(\b[a-z][a-z0-9+.-]{1,20}://[^\s/:@\"'`]+:)([^\s/@\"'`]+)(?=@)")
SAS_RE = re.compile(r"(?i)(?<=[?&])(sig=)([^&\s#<>\"'`)]{16,})")
BASIC_RE = re.compile(r"\b(Basic\s+)([A-Za-z0-9+/]{12,}={0,2})(?![A-Za-z0-9+/=])")
TICKET_SHAPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{0,9}-[0-9]+")  # slug and scope policy
TICKET_KEY_RE = re.compile(r"[A-Z][A-Z0-9]{1,9}-[0-9]{1,6}")  # a value kept as a ticket key (#62)


PLACEHOLDER_RE = re.compile(
    r"(?i)[x*.#_-]{3,}|change[_-]?me|placeholder|redacted"
    # a placeholder word after the prefix, letters only: `my-Zq8v...` is a secret, not a placeholder
    r"|(?:your|my|example|dummy|fake|sample)[_-][a-z_-]*"
    r"(?:key|token|secret|pass(?:word)?|here|value)[a-z_-]*"
)
ENV_NAME_RE = re.compile(r"[A-Z][A-Z]*(?:_[A-Z]+)+")
PLACEHOLDER_STARTS = ("$", "<", "{", "%", "(", "[")


def assign_value_is_secret(value: str) -> bool:
    if (
        value.startswith(PLACEHOLDER_STARTS)
        or TICKET_KEY_RE.fullmatch(value)
        or PLACEHOLDER_RE.fullmatch(value)
        or ENV_NAME_RE.fullmatch(value)
    ):
        return False
    mixed = re.search(r"[0-9]", value) is not None and re.search(r"[A-Za-z]", value) is not None
    return (len(value) >= 8 and mixed) or len(value) >= 20  # the key already names a secret (#62)


# After `name: ` a word in letters only, lower case or capitalised, followed by another word,
# opens a sentence: "token: yenilenemeyeceğinden oturum düştü" (upstream #1530).
PROSE_SEP_RE = re.compile(r":[ \t]+$")
PROSE_NEXT_RE = re.compile(r"[ \t]+[^\W\d_]{2,}")


def assign_is_secret(match: re.Match[str]) -> bool:
    value = match.group(2)
    prose = (
        PROSE_SEP_RE.search(match.group(1)) is not None
        and value.isalpha()
        and value[1:].islower()
        and PROSE_NEXT_RE.match(match.string, match.end()) is not None
    )
    return not prose and assign_value_is_secret(value)


def url_password_is_secret(value: str) -> bool:
    return not value.startswith(PLACEHOLDER_STARTS) and PLACEHOLDER_RE.fullmatch(value) is None


def signature_is_secret(value: str) -> bool:
    return True


def basic_value_is_secret(value: str) -> bool:
    try:
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), validate=True).decode("ascii")
    except binascii.Error, UnicodeDecodeError:
        return False
    return re.fullmatch(r"[\w.@+-]{1,64}:[\x21-\x7e]{4,}", decoded) is not None


def on_value(check: Callable[[str], bool]) -> Callable[[re.Match[str]], bool]:
    return lambda match: check(match.group(2))


ASSIGN_KINDS: tuple[tuple[str, re.Pattern[str], Callable[[re.Match[str]], bool]], ...] = (
    ("key=value", ASSIGN_RE, assign_is_secret),
    ("key=value", SETX_RE, on_value(assign_value_is_secret)),
    ("key=value", FLAG_RE, on_value(assign_value_is_secret)),
    ("key=value", AUTH_RE, on_value(assign_value_is_secret)),
    ("url-credentials", URL_CREDENTIALS_RE, on_value(url_password_is_secret)),
    ("curl-user", CURL_USER_RE, on_value(url_password_is_secret)),
    ("sas-signature", SAS_RE, on_value(signature_is_secret)),
    ("basic-auth", BASIC_RE, on_value(basic_value_is_secret)),
)


def strip_format(text: str) -> str:
    """Drop Unicode format characters (Cf: zero-width, bidi marks) that can hide a secret."""
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def find_secrets(text: str | None) -> list[str]:
    text = strip_format(text or "")
    kinds = [kind for kind, regex in SECRET_RES if regex.search(text)]
    for kind, regex, is_secret in ASSIGN_KINDS:
        if kind not in kinds and any(is_secret(m) for m in regex.finditer(text)):
            kinds.append(kind)
    return kinds


def redact(text: str | None) -> str:
    text = text or ""
    stripped = strip_format(text)
    if stripped != text and find_secrets(stripped):
        text = stripped
    for kind, regex in SECRET_RES:
        text = regex.sub(f"[redacted:{kind}]", text)
    for kind, regex, is_secret in ASSIGN_KINDS:

        def sub(
            match: re.Match[str],
            kind: str = kind,
            is_secret: Callable[[re.Match[str]], bool] = is_secret,
        ) -> str:
            if is_secret(match):
                return match.group(1) + f"[redacted:{kind}]"
            return match.group(0)

        text = regex.sub(sub, text)
    return text


def chunks(text: str, limit: int = CHUNK_BYTES) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(text):
        n = 1500
        while n > 1 and len(json.dumps(text[i : i + n], ensure_ascii=False).encode()) > limit:
            n //= 2
        out.append(text[i : i + n])
        i += n
    return out or [""]
