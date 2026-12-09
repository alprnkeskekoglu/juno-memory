"""The one line Juno shows when an interactive session starts, in its own voice.

The card run writes a few lines for the next sessions (a pool); each session start takes one,
so sessions opened one after another never show the same line. When the pool is empty or old,
a line from the small template set below is shown instead, never one of the last few shown.
The line is shown to the user only (`systemMessage`); it is no instruction to Claude.
"""

import hashlib
import re
import time
from collections.abc import Sequence

POOL_MAX = 6  # lines kept, newest first
POOL_DAYS = 3  # a line older than this reads stale ("the dashboard is done")
PER_RUN = (2, 4)  # lines one card run writes
CHARS = (5, 140)
SHOWN_MAX = 20  # recently shown lines (hashes) a template must not repeat
DOSES = {"juno-playful": "playful", "juno-normal": "normal", "juno-calm": "calm"}

CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")
BAD_RE = re.compile(r"```|<[a-z/!]|\]\(|https?://", re.I)

# (lang, plain) -> band -> lines; plain serves the normal and calm doses: no jokes, no emoji
TEMPLATES: dict[tuple[str, bool], dict[str, tuple[str, ...]]] = {
    ("tr", False): {
        "night": (
            "gece mesaisi mi? ben buradayım, uyku zaten abartılıyor 🌙",
            "saat geç ama fikirler en iyi şimdi geliyor, başlayalım 🦉",
            "herkes uyurken biz kod yazıyoruz, efsane ekip 🌌",
        ),
        "morning": (
            "günaydın! kahve hazırsa ben de hazırım ☕",
            "sabah sabah iş başı, hafızam taze, sen de taze ol 🌅",
            "yeni gün, yeni commit'ler. neyle başlıyoruz? 🚀",
        ),
        "day": (
            "selam! nerede kalmıştık, ben hatırlıyorum merak etme 😄",
            "öğleden sonra enerjisi: tam bir şeyleri bitirme saati 💪",
            "geldin mi? harika, notlarım hazır 📒",
        ),
        "evening": (
            "akşam vardiyası başladı, son bir şey daha diyelim mi? 🌆",
            "iyi akşamlar! bugünü güzel bir commit'le kapatalım ✨",
            "akşam oldu ama ben hâlâ her şeyi hatırlıyorum 😎",
        ),
    },
    ("tr", True): {
        "night": ("iyi geceler, buradayım.", "geç saat, hafıza hazır.", "gece çalışması: hazırım."),
        "morning": ("günaydın, hafıza hazır.", "günaydın, kaldığımız yerden devam.", "günaydın."),
        "day": ("merhaba, hafıza hazır.", "merhaba, kaldığımız yerden devam.", "merhaba."),
        "evening": ("iyi akşamlar, hafıza hazır.", "iyi akşamlar, buradayım.", "iyi akşamlar."),
    },
    ("en", False): {
        "night": (
            "night shift? I'm here, sleep is overrated anyway 🌙",
            "late hour, best ideas. let's go 🦉",
            "everyone's asleep and we're shipping. legendary 🌌",
        ),
        "morning": (
            "good morning! coffee ready? me too ☕",
            "fresh day, fresh memory, fresh commits 🌅",
            "morning! what are we breaking first? 🚀",
        ),
        "day": (
            "hey! where were we? don't worry, I remember 😄",
            "afternoon energy: perfect time to finish something 💪",
            "you're here, great. my notes are ready 📒",
        ),
        "evening": (
            "evening shift starts. one more thing? 🌆",
            "good evening! let's end the day with a nice commit ✨",
            "it's evening and I still remember everything 😎",
        ),
    },
    ("en", True): {
        "night": ("good night, I'm here.", "late hour, memory ready.", "night work: ready."),
        "morning": ("good morning, memory ready.", "good morning, picking up where we left.", "good morning."),
        "day": ("hello, memory ready.", "hello, picking up where we left.", "hello."),
        "evening": ("good evening, memory ready.", "good evening, I'm here.", "good evening."),
    },
}  # fmt: skip


def dose_of(style: object) -> str:
    """`playful`, `normal` or `calm` for a Juno output style (`juno:juno-playful`), else ``."""
    name = str(style or "").rsplit(":", 1)[-1].strip()
    return DOSES.get(name, "")


def lang_of(preset: str, env_lang: str) -> str:
    if preset in ("tr", "en"):
        return preset
    return "tr" if env_lang.lower().startswith("tr") else "en"


def band(hour: int) -> str:
    if hour < 6:
        return "night"
    if hour < 12:
        return "morning"
    if hour < 18:
        return "day"
    return "evening"


def key(text: str) -> str:
    return hashlib.sha256(text.casefold().encode("utf-8")).hexdigest()[:12]


def clean(raw: object) -> str:
    """One displayable line, or `` when the model's text does not fit (newline, markup, length)."""
    if not isinstance(raw, str) or "\n" in raw.strip():
        return ""
    text = " ".join(CONTROL_RE.sub(" ", raw).split())
    if BAD_RE.search(text) or not CHARS[0] <= len(text) <= CHARS[1]:
        return ""
    return text


def instructions(lang: str, dose: str) -> list[str]:
    tone = {
        "playful": "a close friend who teases and jokes, emoji welcome",
        "normal": "warm and friendly, a light touch of humour at most",
        "calm": "calm and warm, no jokes, no emoji",
    }[dose]
    language = "Turkish" if lang == "tr" else "the language the user writes in"
    return [
        f'- "greetings": {PER_RUN[0]}-{PER_RUN[1]} different one-line strings Juno shows the user '
        "when one of their next sessions starts, before they type anything. Juno's voice: "
        f"{tone}; in {language}; addressed to the user; at most {CHARS[1]} chars each. "
        "They may nod to the kind of work in the digest, but never claim what is still pending "
        "or done, never use relative time words (yesterday, this morning, tonight) and never "
        "a name, ticket key, secret or number: a line may show days later in another repo."
    ]


def fresh(pool: Sequence[dict[str, object]], now: float) -> list[dict[str, object]]:
    limit = now - POOL_DAYS * 86400
    out = []
    for row in pool:
        t = row.get("t")
        if isinstance(t, (int, float)) and t >= limit and clean(row.get("text")):
            out.append(row)
    return out[:POOL_MAX]


def pick(
    pool: Sequence[dict[str, object]],
    shown: Sequence[str],
    now: float,
    lang: str,
    dose: str,
) -> tuple[str, list[dict[str, object]], list[str]]:
    """The line to show, the pool without it and the updated shown list."""
    rows = [r for r in fresh(pool, now) if key(str(r["text"])) not in shown]
    if rows:
        line = str(rows[0]["text"])
        rest = rows[1:]
    else:
        rest = []
        hour = time.localtime(now).tm_hour
        options = TEMPLATES[(lang, dose != "playful")][band(hour)]
        unseen = [t for t in options if key(t) not in shown]
        line = (unseen or list(options))[0]
    return line, rest, [key(line), *[s for s in shown if s != key(line)]][:SHOWN_MAX]
