"""One word can be the whole fact (#8): which two lines are one without anybody's judgement."""

import unittest

from juno.core import dupcand, sameline, writegate

# A frame and the words that may stand in its gap; each pair of a row is two facts.
ENGLISH = (
    # verbs
    ("The export job {} the ledger table every night", "reads", "writes", "locks", "drops"),
    ("npm {} fails behind the proxy when npmrc has no entry", "install", "publish", "audit"),
    ("{} the memory limit when the worker restarts during an import", "Increase", "Decrease"),
    ("The hook {} the branch before the build starts", "creates", "deletes", "merges"),
    ("Always {} the queue before a release", "drain", "fill", "pause"),
    ("The cache {} the old entry after a deploy", "keeps", "evicts"),
    ("The scheduler {} a failed job on its own", "retries", "skips"),
    # objects
    ("{} use the shared client of the billing module", "Imports", "Exports", "Refunds"),
    ("The nightly task rebuilds the {} index", "search", "price", "order"),
    ("Set the {} in the header of each request", "token", "locale", "trace"),
    ("The {} pages are kept for a month", "scraped", "scrapped"),
    ("The {} forms go to the archive", "filed", "filled"),
    ("The parser rejects a {} without a header row", "csv", "tsv"),
    ("The report counts the {} of the last run", "errors", "warnings"),
    # tools
    ("Use {} to pin the versions of the service", "poetry", "pip", "uv"),
    ("{} needs the container name when a pod has a sidecar", "stern", "k9s"),
    ("Run the checks with {} before a push", "make", "tox", "nox"),
    ("Call {} with the full path of the config", "ruff", "mypy"),
    ("Pass {} to the search command in this repo", "-r", "-R", "-l"),
    # environments and places
    ("The flag is switched on in {}", "staging", "production", "dev"),
    ("The logs of the worker are kept on the {} host", "local", "remote"),
    ("The bucket lives in the {} region", "eu", "us"),
    ("Copy the dump {} the backup volume", "to", "from"),
    ("Clear the cache {} the deploy", "before", "after"),
    ("The service listens on port {}", "8080", "8081"),
    ("The build {} be green on a fork", "must", "can", "may"),
    # people
    ("The {} approves the change before a merge", "owner", "author", "reviewer"),
    ("Ask the {} team about the refund rule", "finance", "support", "sales"),
    ("{} answers the alert in the first hour", "Mira", "Deniz"),
)
TURKISH = (
    ("Aktarım işi gece tabloyu {}", "okur", "yazar", "siler", "kilitler"),
    ("Yayından önce kuyruğu {}", "boşalt", "doldur", "durdur"),
    ("Bellek sınırını içe aktarmadan önce {}", "artır", "azalt"),
    ("{} ortak istemciyi kullanır", "Ödemeler", "İadeler", "Faturalar"),
    ("Raporu {} takımına sor", "finans", "destek", "satış"),
    ("Sürümleri {} ile sabitle", "poetry", "pip"),
    ("Bayrak {} ortamında açık", "test", "canlı"),
    ("Değişikliği {} onaylar", "yazar", "sahip", "yönetici"),
    ("Yedeği {} kopyala", "kovaya", "kovadan"),
    ("Önbelleği yayından {} temizle", "önce", "sonra"),
    ("Derleme dalda yeşil {}", "olmalı", "olmamalı"),
    ("İstemci {} bağlanır", "sunucuya", "kuyruğa"),
)
# Not one word, but as easy to take for one fact.
WHOLE = (
    ("On a mac write sed -i '' first", "On a mac write sed -i first"),
    ("End the flags with -- before the prompt", "End the flags before the prompt"),
    ("The primary writes to the replica", "The replica writes to the primary"),
    ("Copy it from the draft folder into the live folder", "Copy it from the live folder into the draft folder"),
    ("Never run the batch at night", "Run the batch at night"),
    ("The batch runs only on Monday", "The batch runs on Monday"),
    ("Quote the glob", "Quote the glob if the folder is empty"),
    ("Quote the glob", "Quote the glob, or 2 commands stop"),
    ("Restart the worker", "Restart the worker, or it does not drain"),
    ("The job is blocked", "The job blocks"),
    ("The build must be green on a fork", "The build is green on a fork"),
    ("The build must be green", "The build should be green"),
    ("Is the queue drained?", "The queue is drained"),
    ("Use pip in the image", "Use pip in the image, or uv"),
    ("Use pip in the image", "Use pip in the image, otherwise use uv"),
    ("Use plan A for the move", "Use the plan for the move"),
    ("The queue is drained", "The queue is drained so far"),
    ("Do not stop the job", "Do not stop the job because the disk is full"),
    ("Exports use the old client", "Exports do not always use the old client"),
    ("Sunucu istemciyi arar", "İstemci sunucuyu arar"),
    ("Kuyruğu yeniden başlat", "Kuyruğu yeniden başlatma"),
)  # fmt: skip
SAME = (
    ("The export job writes the ledger table", "Export jobs write the ledger table"),
    ("The export job writes the ledger table", "The export job writes the ledger table."),
    ("Always quote the glob", "Quote the glob"),
    ("You must quote the glob", "Quote the glob"),
    ("You should not quote the glob", "Do not quote the glob"),
    ("Quote the glob in zsh", "In zsh, quote the glob"),
    ("Never run the batch by hand", "Do not run the batch by hand"),
    ("Don't run the batch by hand", "Never run the batch by hand"),
    ("The build can't reach the registry", "The build cannot reach the registry"),
    ("Quote `--include` in the shell", "Quote --include in the shell"),
    ("Run make lint before committing", "Run make lint before commit"),
    ("The cache is stale after a deploy", "The caches are stale after deploys"),
    ("Pause the queue before a release", "Before a release, pause the queue"),
    ("The scheduler retries a failed job", "Schedulers retry failed jobs"),
    ("The parser stops at an empty row", "The parser is stopping at empty rows"),
    ("Retry the upload", "Retry the uploads"),
    ("Drain the queue", "Please drain the queue"),
    ("Quote the glob", "Quote the glob, because the command stops"),
    ("Pin the version", "Pin the version because the lockfile drifts"),
    ("Clear the cache", "Clear the cache so the old page goes"),
    ("The worker copies the file", "The workers copy the file"),
    ("The hook's log is kept", "The hook log is kept"),
    ("Set a timeout on the client", "Set timeouts on the client"),
    ("Tabloyu yeniden oluştur", "tabloyu yeniden oluştur."),
    ("Klasörleri temizle", "Klasörü temizle"),
    ("Yayından önce kuyruğu durdur", "Yayından önce kuyruğu durdurmalı"),
    ("Kuyruğu mutlaka durdur", "Kuyruğu durdur"),
    ("Aktarım işi tabloyu yazar", "Aktarım işi tabloları yazar"),
    ("Kuyruğu yeniden başlat", "kuyrugu yeniden baslat"),
)  # fmt: skip


def pairs(rows: tuple[tuple[str, ...], ...]) -> list[tuple[str, str]]:
    """Each word of a row against the first one."""
    return [(f.format(first), f.format(w)) for f, first, *rest in rows for w in rest]


class OneWord(unittest.TestCase):
    def check(self, found: list[tuple[str, str]], *presets: str) -> None:
        for a, b in [*found, *((b, a) for a, b in found)]:
            for preset in presets:
                with self.subTest(old=a, new=b, preset=preset):
                    self.assertEqual(sameline.compare(a, b, preset), "")
                    self.assertIsNone(writegate.duplicate([a], b, preset))
                    row = f"- {a} · triggers: x · ev; segment abcd1234 · 2026-01-01"
                    self.assertIsNone(dupcand.find([row], b, preset))

    def test_a_tense_a_small_preposition_and_now_make_another_fact(self) -> None:
        self.check(
            [
                ("The build uses node 20", "The build used node 20"),
                ("Delete the old bucket", "Deleted the old bucket"),
                ("The export runs at 5", "The export runs in 5"),
                ("The report is on the server", "The report is in the server"),
                ("The staging login is broken", "The staging login is broken now"),
                ("Derleme node 20 kullanıyor", "Derleme node 20 kullanıyordu"),
                ("Giriş sayfası bozuk", "Giriş sayfası artık bozuk"),
            ],
            "none",
            "multi",
        )

    def test_another_word_in_one_place_is_another_fact(self) -> None:
        english, turkish = pairs(ENGLISH), pairs(TURKISH)
        self.assertGreaterEqual(len(english), 40)
        self.assertGreaterEqual(len(turkish), 18)
        self.assertGreaterEqual(len(english) + len(turkish), 60)
        self.check(english, "none", "multi")
        self.check(turkish, "tr", "multi")

    def test_roles_limits_and_negations_count(self) -> None:
        self.check(list(WHOLE), "tr", "multi")

    def test_nobody_may_call_them_one_lesson(self) -> None:
        for a, b in [*pairs(ENGLISH), *pairs(TURKISH)]:
            with self.subTest(a=a, b=b):
                self.assertTrue(sameline.contradicts(a, b, "multi"))
                row = f"- {a} · triggers: --include · ev; segment abcd1234 · 2026-01-01"
                self.assertFalse(dupcand.related(row, b, ["--include"], "ev", "multi"))
                self.assertFalse(dupcand.related_self(a, b, "multi"))

    def test_two_commands_are_two_facts_in_whatever_words_the_rest_is(self) -> None:
        for a, b in (
            ("npm install fails behind the proxy unless the registry is set in npmrc",
             "npm publish fails behind the proxy unless the token is set in npmrc"),
            ("The export job reads the ledger table in one batch",
             "The export job writes the invoice table in one batch"),
            ("Restart the worker on staging when the queue is full",
             "Restart the worker on production when the queue is slow"),
            ("Run the import for the shop table when the lock is free",
             "Never run the import for the order table when the lock is free"),
            ("Grant the reader role to the account of the exporter",
             "Revoke the reader role from the account of the exporter"),
            ("The script succeeds although the last command failed",
             "The script fails although the last command succeeded"),
            ("Copy the dump to the backup volume", "Copy the dump from the backup volume"),
        ):  # fmt: skip
            self.assertTrue(sameline.contradicts(a, b), (a, b))
            self.assertTrue(sameline.contradicts(b, a), (a, b))

    def test_a_rewording_is_no_contradiction(self) -> None:
        for a, b in (
            ("a variable holding several words is not word-split in an exec command",
             "a variable holding several names is not word-split in a for loop"),
            ("Quote the glob in the shell", "Quote the glob in the shell and the script"),
            ("An unquoted glob that hits nothing stops zsh", "Quote every star, the shell ends without a match"),
            ("Wants short answers", "Prefers answers that fit in a few lines"),
        ):  # fmt: skip
            self.assertFalse(sameline.contradicts(a, b))


class Rewording(unittest.TestCase):
    def test_the_same_words_are_one_line(self) -> None:
        self.assertGreaterEqual(len(SAME), 25)
        for a, b in SAME:
            for old, new in ((a, b), (b, a)):
                with self.subTest(old=old, new=new):
                    self.assertTrue(sameline.compare(old, new, "multi"))
                    self.assertFalse(sameline.contradicts(old, new, "multi"))

    def test_the_line_with_the_reason_is_named_and_kept(self) -> None:
        short, long = "Quote the glob", "Quote the glob, because the command stops"
        self.assertEqual(sameline.compare(short, long), "new")
        self.assertEqual(sameline.compare(long, short), "old")
        self.assertTrue(sameline.covers(long, short))
        self.assertFalse(sameline.covers(short, long))
        row = f"- {long} · src: x · 2026-01-01"
        text = f"# T\n\n{row}\n"
        self.assertEqual(
            writegate.add_item(text, f"- {short} · 2026-02-01", "none"), (text, "same")
        )


if __name__ == "__main__":
    unittest.main()
