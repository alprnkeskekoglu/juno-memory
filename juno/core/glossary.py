# ruff: noqa: RUF001
"""Turkish word stems to English search words, for the recall prefetch (#recall) and for
`juno search` under the Turkish presets.

The vault is written in English and prompts often are not; the hook runs before any model
could translate, so a fixed list of everyday software words bridges the gap. On 33 questions
with no English words at all it lifted top-3 hits from 0% to 36%, and it kept the normal set at
94-97%. Written as general vocabulary, not from the evaluation questions."""

from juno.core import fold, trstem

GLOSSARY: dict[str, str] = {
    "hata": "error bug",
    "hatal": "error wrong",
    "çök": "crash",
    "uyarı": "warning",
    "karar": "decision decided",
    "kural": "rule",
    "tercih": "preference",
    "bildirim": "notification push",
    "kuyruk": "queue",
    "işçi": "worker",
    "görev": "task job",
    "zamanla": "schedule scheduler",
    "tekrar dene": "retry",
    "yeniden dene": "retry",
    "deneme": "retry attempt",
    "zaman aşım": "timeout",
    "gecikme": "latency delay",
    "önbellek": "cache",
    "veritaban": "database",
    "tablo": "table",
    "sorgu": "query sql",
    "sütun": "column",
    "dizin": "index directory",
    "arama": "search",
    "dağıtım": "deploy deployment rollout",
    "yayın": "release",
    "sürüm": "version release",
    "geri al": "rollback revert undo",
    "dal": "branch",
    "birleştir": "merge",
    "inceleme": "review",
    "test": "test",
    "kapsam": "coverage scope",
    "mutasyon": "mutation",
    "ortam": "environment env",
    "değişken": "variable env",
    "ayar": "config setting",
    "yapılandır": "config configuration",
    "yetki": "permission auth authorization",
    "kimlik doğrula": "authentication auth",
    "oturum": "session login",
    "giriş": "login",
    "şifre": "password",
    "gizli": "secret private",
    "güvenlik": "security",
    "denetim": "audit",
    "günlük": "log journal",
    "kayıt": "log record",
    "izleme": "monitoring",
    "rapor": "report",
    "pano": "dashboard",
    "şablon": "template",
    "sayfa": "page pagination",
    "açılır liste": "dropdown",
    "buton": "button",
    "ekran": "screen ui",
    "arayüz": "ui interface",
    "istek": "request",
    "yanıt": "response",
    "cevap": "response answer",
    "uç nokta": "endpoint",
    "rota": "route",
    "yönlendir": "redirect route",
    "kapsayıcı": "container",
    "konteyner": "container",
    "sunucu": "server",
    "istemci": "client",
    "eklenti": "plugin extension",
    "paket": "package",
    "bağımlılık": "dependency",
    "derleme": "build",
    "boru hattı": "pipeline",
    "iş akışı": "workflow",
    "akış": "flow workflow",
    "adım": "step",
    "gece": "nightly night",
    "haftalık": "weekly",
    "sprint": "sprint",
    "dondur": "freeze",
    "müşteri": "customer partner",
    "kullanıcı": "user",
    "segment": "segment",
    "kampanya": "campaign",
    "e-posta": "email",
    "eposta": "email",
    "mesaj": "message",
    "sms": "sms",
    "yerelleştir": "localization",
    "dil": "language locale",
    "çeviri": "translation",
    "özellik bayrağ": "feature flag",
    "bayrak": "flag",
    "özellik": "feature",
    "sınır": "limit cap",
    "kota": "quota limit",
    "bütçe": "budget",
    "maliyet": "cost",
    "ücret": "paid pricing cost",
    "ücretsiz": "free oss",
    "açık kaynak": "open source oss",
    "lisans": "license",
    "sağlayıcı": "provider vendor",
    "araç": "tool",
    "ajan": "agent",
    "model": "model",
    "bellek": "memory",
    "hafıza": "memory vault",
    "not": "note",
    "kart": "card",
    "dosya": "file",
    "klasör": "folder directory",
    "yol": "path",
    "bağlantı": "link",
    "eşitle": "sync",
    "senkron": "sync",
    "yedek": "backup",
    "arşiv": "archive",
    "sil": "delete remove",
    "taşı": "move migrate",
    "göç": "migration migrate",
    "güncelle": "update upgrade",
    "kur": "install setup",
    "kaldır": "remove uninstall",
    "başlat": "start launch",
    "durdur": "stop",
    "sinyal": "signal",
    "çıkış kodu": "exit code",
    "bekle": "wait",
    "takıl": "stuck hang",
    "boş": "empty blank",
    "eksik": "missing",
    "yanlış": "wrong incorrect",
    "neden": "why cause reason",
    "kök neden": "root cause",
    "düzelt": "fix",
    "çözüm": "fix solution",
    "geçici çözüm": "workaround",
    "gözden geçir": "review",
    "onay": "approval approve",
    "değerlendir": "eval evaluation",
    "ölçüm": "metric measurement",
    "puan": "score",
    "seviye": "level",
    "kariyer": "career ladder",
    "mülakat": "interview",
    "işe alım": "hiring",
    "toplantı": "meeting",
    "belge": "document doc",
    "dokümantasyon": "docs documentation",
    "yapay zeka": "ai llm",
    "istem": "prompt",
    "başlık": "header title heading",
    "gövde": "body payload",
    "yük": "payload load",
    "sözleşme": "contract",
    "hizmet": "service",
    "servis": "service",
    "mikroservis": "microservice",
    "zamanlayıcı": "scheduler",
    "kopya": "copy clone",
    "klon": "clone",
    "sessiz": "silence mute quiet",
    "sustur": "silence mute",
    "mükerrer": "duplicate dedupe",
    "izin": "permission allow",
    "izni": "permission allow",
    "temiz": "cleanup clean",
    "doğrula": "validation verify verification",
    "gölge": "shadow",
}
STEM_MIN = 3
PREFIX_STEM = 5
VOICELESS = frozenset("çfhkpsşt")
# "not" is a Turkish stem too (note), but in a search wording the English word is far likelier.
ENGLISH = frozenset(w for v in GLOSSARY.values() for w in v.split()) | {"not"}
ENGLISH_ENDINGS = ("s", "es", "d", "ed", "ing")


def is_english(word: str) -> bool:
    """One of the glossary's English words, or a plain -s/-ed/-ing form of one."""
    return word in ENGLISH or any(
        word.endswith(end) and word[: -len(end)] in ENGLISH for end in ENGLISH_ENDINGS
    )


def turkish_form(word: str, stem: str) -> bool:
    """Whether `word` reads as a Turkish form of `stem`, for search: not an English word, and
    for a short ASCII stem (not, sil, rota, pano) the stem itself, the stem before a Turkish
    letter, or the stem under a case ending, so "notion", "silence" and "rotate" stay English."""
    if is_english(word) or not word.startswith(stem):
        return False
    rest = word[len(stem) :]
    if len(stem) < PREFIX_STEM and rest[:1] == "s" and rest[1:2] not in ("ı", "i", "u", "ü"):
        return False  # only "-si" is an ending there: `yükselt` (raise) is not `yük` (load)
    if len(stem) >= PREFIX_STEM or not stem.isascii() or not rest or not rest.isascii():
        return True
    if rest.startswith("t") and stem[-1] not in VOICELESS:
        return False  # Turkish has -te/-ta/-ten only after a voiceless consonant
    return stem in trstem.candidates(trstem.norm(word), "tr")


def matches(text: str, strict: bool = False) -> list[tuple[str, str]]:
    """(word or phrase, English words) for each glossary stem in `text`, in glossary order: a
    word that starts with a stem (with `strict`, a Turkish form of it), or the phrase itself for
    a two-word stem. Stems shorter than STEM_MIN letters never match."""
    low = text.casefold().replace("i̇", "i")
    words = list(dict.fromkeys(w.strip("'?,.!:;()\"") for w in low.split()))
    out: list[tuple[str, str]] = []
    for stem, english in GLOSSARY.items():
        if len(stem) < STEM_MIN:
            continue
        if " " in stem:
            out += [(stem, english)] if stem in low else []
            continue
        for word in words:
            if turkish_form(word, stem) if strict else word.startswith(stem):
                out.append((word, english))
    return out


def english_terms(text: str) -> list[str]:
    """English words for the Turkish stems in `text`: a word that starts with a stem, or the
    phrase itself for a two-word stem. The recall prefetch adds them all to its search."""
    return list(dict.fromkeys(t for _, english in matches(text) for t in english.split()))


def for_search(text: str, preset: str) -> dict[str, list[str]]:
    """English words per Turkish word of a search wording. Nothing under preset `none`, nothing
    under `multi` for text that does not look Turkish, and English words in a mixed wording are
    not translated again (see `turkish_form`)."""
    if fold.stem_preset(text, preset) != "tr":
        return {}
    out: dict[str, list[str]] = {}
    for word, english in matches(text, strict=True):
        out[word] = list(dict.fromkeys([*out.get(word, []), *english.split()]))
    return out
