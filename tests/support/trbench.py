"""A synthetic 600-file English vault with ten target cards, and a Turkish and an English
query for each (#93): Turkish queries should reach English cards through the glossary.

Everything here is made up. The filler is generated from a fixed seed out of everyday software
words, so the targets compete with many passages that share some of their words."""

import os
import random

FILES = 600
SEED = 93

# (relpath, card text, Turkish query, English query)
TARGETS: list[tuple[str, str, str, str]] = [
    (
        "handoffs/alert-snooze.md",
        "# Handoffs\n\n## 2026-10-02 10:15 · - · silence a noisy job alert · 0a1b2c01\n"
        "The nightly export job alert fired on every retry. We silenced the noisy alert and "
        "snoozed it for a week, then raised the threshold to three failures in a row.\n",
        "gürültülü job alarmını sessize aldık",
        "silence noisy job alert snooze",
    ),
    (
        "knowledge/duplicate-orders.md",
        "# Duplicate order rows\n\nThe importer wrote each order twice after a retry. A dedupe "
        "step keyed on the order id now removes the duplicate rows before the load.\n",
        "mükerrer sipariş kayıtlarını nasıl ayıklamıştık",
        "duplicate order rows dedupe",
    ),
    (
        "knowledge/cache-folder-permission.md",
        "# Cache folder permission denied\n\nThe worker ran as another user and got permission "
        "denied when it wrote to the cache folder. The folder is now created by the worker user "
        "at startup.\n",
        "önbellek klasörüne yazma izni hatası",
        "cache folder permission denied",
    ),
    (
        "notes/branch-cleanup.md",
        "# Stale branch cleanup\n\nA weekly script deletes merged branches older than 90 days. "
        "Protected branches are skipped and the cleanup posts a list before it deletes.\n",
        "eski dalların temizliği için script",
        "stale branch cleanup script",
    ),
    (
        "handoffs/email-verification.md",
        "# Handoffs\n\n## 2026-10-05 14:40 · - · email verification links · 0a1b2c05\n"
        "Email verification links expired after ten minutes, so slow users could not finish "
        "sign-up. The verification window is now 24 hours.\n",
        "e-posta doğrulama linkinin süresi doluyordu",
        "email verification link expired",
    ),
    (
        "knowledge/shadow-traffic.md",
        "# Shadow traffic for the ranking service\n\nFive percent of search requests are "
        "mirrored as shadow traffic to the new ranking service and the responses are compared "
        "offline. No user sees the shadow results.\n",
        "yeni sıralama servisi için gölge trafik denemesi",
        "shadow traffic ranking comparison",
    ),
    (
        "decisions/payment-timeout.md",
        "# Payment gateway timeout\n\n## Current\n\n- The payment gateway timeout is 15 seconds, "
        "up from 5, because card checks abroad took longer (user x, 2026-10-08)\n",
        "ödeme geçidinde zaman aşımı süresini artırdık",
        "payment gateway timeout",
    ),
    (
        "handoffs/release-rollback.md",
        "# Handoffs\n\n## 2026-10-09 18:05 · - · release rollback · 0a1b2c08\n"
        "Rolled back release 4.2 after checkout page errors and reverted its migration. The "
        "fix ships in 4.2.1.\n",
        "ödeme sayfası hataları yüzünden sürümü geri aldık",
        "release rollback checkout errors",
    ),
    (
        "knowledge/disk-full.md",
        "# Disk full on build agents\n\nDocker layer cache filled the disk on the build agents. "
        "A nightly prune now keeps the cache under 20 GB.\n",
        "derleme makinelerinde disk doldu",
        "disk full build agents prune",
    ),
    (
        "notes/notification-quota.md",
        "# Push notification quota\n\nThe provider throttled push notifications above a "
        "thousand a minute. Sends are now batched and spread over the hour.\n",
        "bildirim kotası aşılınca ne yapmıştık",
        "push notification quota throttled",
    ),
]

SUBJECTS = (
    "the export job", "the nightly report", "the billing worker", "the search index",
    "the login page", "the payment service", "the email sender", "the cache layer",
    "the deploy pipeline", "the alert router", "the disk monitor", "the order importer",
    "the release train", "the build agent", "the ranking service", "the push sender",
    "the sync job", "the audit log", "the config loader", "the session store",
    "the checkout page", "the queue consumer", "the backup task", "the api gateway",
)  # fmt: skip
VERBS = (
    "timed out", "failed twice", "was retried", "was rolled back", "got slower",
    "was moved to a new host", "logged a warning", "needed a restart", "was split in two",
    "dropped some rows", "hit its limit", "was reviewed", "got a new owner", "was paused",
    "raised an error", "was upgraded", "ran out of memory", "was renamed",
)  # fmt: skip
DETAILS = (
    "after the last release", "during the nightly run", "when traffic peaked",
    "because a config value was wrong", "on the staging environment", "for one customer",
    "after a dependency update", "while the database was busy", "on the first retry",
    "behind the feature flag", "in the weekly report", "after the migration",
    "with no alert", "under load", "when the queue was full", "for about an hour",
)  # fmt: skip
FOLLOWUPS = (
    "We added a test.", "The fix is in review.", "A ticket tracks the follow-up.",
    "The alert threshold stays as is.", "The runbook has the steps.", "No data was lost.",
    "We will check it again next sprint.", "The metric is on the dashboard.",
    "A retry with backoff solved it.", "The owner signed off.",
)  # fmt: skip
FOLDERS = ("handoffs", "knowledge", "notes", "tasks", "decisions", "ideas")


def sentence(rng: random.Random) -> str:
    text = f"{rng.choice(SUBJECTS)} {rng.choice(VERBS)} {rng.choice(DETAILS)}."
    return text[0].upper() + text[1:] + " " + rng.choice(FOLLOWUPS)


def filler(rng: random.Random, n: int) -> tuple[str, str]:
    folder = FOLDERS[n % len(FOLDERS)]
    title = rng.choice(SUBJECTS).removeprefix("the ").capitalize()
    sections = []
    for s in range(rng.randint(2, 4)):
        body = " ".join(sentence(rng) for _ in range(rng.randint(3, 6)))
        sections.append(f"## {title} part {s + 1}\n\n{body}\n")
    return f"{folder}/item-{n:03d}.md", f"# {title} {n}\n\n" + "\n".join(sections)


def heavy_files(rng: random.Random) -> dict[str, str]:
    """Files every vault has and that rank high: rules, self, pitfalls."""
    rules = "\n".join(f"- {sentence(rng)}" for _ in range(12))
    return {
        "rules/global.md": f"# Global rules\n\n{rules}\n",
        "self/working-style.md": f"# Working style\n\n{sentence(rng)} {sentence(rng)}\n",
        "pitfalls.md": "# Pitfalls\n\n" + "\n".join(f"- {sentence(rng)}" for _ in range(20)),
    }


def build(vault: str, files: int = FILES) -> list[str]:
    """Write the vault and return its relpaths: the targets, a few heavy files, filler."""
    rng = random.Random(SEED)
    docs = {rel: text for rel, text, _, _ in TARGETS}
    docs.update(heavy_files(rng))
    n = 0
    while len(docs) < files:
        rel, text = filler(rng, n)
        docs[rel] = text
        n += 1
    for rel, text in docs.items():
        path = os.path.join(vault, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
    return list(docs)
