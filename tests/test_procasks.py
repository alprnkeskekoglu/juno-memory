"""#132: a procedure's `asks`, the user's own words, in the description of its skill."""

import contextlib
import io
import json
import os
import unittest

from juno.adapters import learnio, procrunio, skillsync
from juno.core import doctor_learning, procasks, procfmt, skillfmt, vaultfmt
from tests.support import procflows, skillselect
from tests.support.cardcase import CardCase
from tests.test_writegate_cli import QUOTE, Base

LIMITS = procasks.Limits("tr", ("ve", "bunu", "için"), (), ("Deniz", "Jane Doe"), ["ABC"])
STEPS = ["sitectl build page.html", "sitectl publish page.html"]
DIGEST = "Commands: sitectl build page.html ; sitectl publish page.html\n"
ASKS = ["siteye yükle", "sayfayı yayınla", "yeni sürüm koy", "canlıya gönder"]
FIELDS: dict[str, object] = {
    "title": "Publish the page",
    "when": "a published page needs a new version",
    "asks": ASKS,
}


def accept(phrase: str, *prompts: str) -> str:
    return procasks.accept(phrase, prompts or (phrase,), LIMITS)


class Phrase(unittest.TestCase):
    def test_the_user_s_words_without_the_filler_around_them(self) -> None:
        self.assertEqual(accept("bunu siteye yükle"), "siteye yükle")
        self.assertEqual(accept("Siteye Yükle", "bunu siteye yükle"), "siteye yükle")

    def test_an_invented_phrase_is_dropped(self) -> None:
        self.assertEqual(accept("sayfayı yayınla", "bunu siteye yükle"), "")
        self.assertEqual(accept("site yükle", "bunu siteye yükle"), "")
        self.assertEqual(accept("siteye yük", "bunu siteye yükle"), "")
        self.assertEqual(accept("siteye yükle", "siteye\nyükle"), "")  # two lines, two sentences

    def test_ticket_keys_paths_numbers_and_flags_are_removed(self) -> None:
        self.assertEqual(accept("ABC-12 için sayfayı yayınla"), "sayfayı yayınla")
        self.assertEqual(accept("sayfayı src/page.html yayınla"), "sayfayı yayınla")
        self.assertEqual(accept("publish --fast page 12"), "publish page")
        self.assertEqual(accept("ABC-12 yayınla"), "")  # one word is left

    def test_a_name_or_an_address_drops_the_phrase(self) -> None:
        self.assertEqual(accept("raporu Deniz için hazırla"), "")
        self.assertEqual(accept("Deniz'e raporu gönder"), "")
        self.assertEqual(accept("Deniz\u2019in raporu hazırla"), "")
        self.assertEqual(accept("send jane doe the report"), "")
        self.assertEqual(accept("raporu a.b@example.com adresine yolla"), "")
        self.assertEqual(accept("send jane the report"), "send jane the report")  # not listed

    def test_a_phrase_clipped_out_of_a_longer_word_is_not_what_was_typed(self) -> None:
        for phrase, prompt in (
            ("raporu gönder jane", "raporu gönder jane.roe@corp.example adresine"),
            ("raporu gönder ABC", "raporu gönder ABC-123"),
            ("raporu gönder acme", "raporu gönder acme/secret-repo"),
            ("example sitesini güncelle", "jane@shop-example sitesini güncelle"),
        ):
            self.assertEqual(accept(phrase, prompt), "", phrase)
        self.assertEqual(accept("sayfayı yayınla", "(Sayfayı yayınla)!"), "Sayfayı yayınla")

    def test_a_paste_is_not_the_user_s_wording(self) -> None:
        pasted = '<pasted_content id="1">\nsayfayı yayınla\n</pasted_content>\nşuna bak'
        self.assertEqual(accept("sayfayı yayınla", pasted), "")
        self.assertEqual(accept("sayfayı yayınla", "```\nsayfayı yayınla\n```"), "")

    def test_a_general_phrase_is_refused(self) -> None:
        for phrase in ("bunu yap", "devam et", "do it again", "run tests", "commit and push"):
            self.assertEqual(accept(phrase), "", phrase)
        custom = LIMITS._replace(stoplist={"rapor", "hazirla"})
        self.assertEqual(procasks.accept("rapor hazırla", ["rapor hazırla"], custom), "")

    def test_two_to_six_words(self) -> None:
        self.assertEqual(accept("yayınla"), "")
        self.assertEqual(accept("one page two page red page blue"), "")

    def test_nothing_that_could_end_the_yaml_string_or_the_list_is_left(self) -> None:
        self.assertEqual(accept('sayfayı "yeni" yayınla'), "sayfayı yeni yayınla")
        self.assertEqual(accept("sayfayı, [hemen] yayınla: # şimdi"), "sayfayı yayınla şimdi")
        self.assertEqual(accept("sayfayı \\ yayınla"), "sayfayı yayınla")

    def test_a_full_list_gives_up_the_phrase_that_matched_least(self) -> None:
        counts = {procasks.key(a): n for a, n in zip(ASKS, (3, 1, 2, 5), strict=True)}
        new = ["linki güncelle", "sayfayı değiştir"]
        self.assertEqual(
            procasks.merged(ASKS, new, counts), [ASKS[0], ASKS[2], ASKS[3], "linki güncelle"]
        )
        self.assertEqual(procasks.merged(ASKS[:2], new, counts), [*ASKS[:2], *new])
        self.assertEqual(procasks.merged(ASKS, ["Siteye yükle", "hemen siteye yükle"], {}), ASKS)
        self.assertEqual(procasks.merged([], [*ASKS, "beşinci bir söz"], {}), ASKS)
        some = [*ASKS[2:], "beşinci bir söz"]  # fills the list and pushes nothing out of it
        self.assertEqual(procasks.merged(ASKS[:2], some, {}), ASKS)


class Description(unittest.TestCase):
    def test_the_phrases_follow_the_when_line(self) -> None:
        self.assertEqual(
            skillfmt.description({**FIELDS, "asks": ASKS[:2]}, 280),
            "Use when a published page needs a new version, or the user says "
            '"siteye yükle", "sayfayı yayınla". Publish the page.',
        )
        self.assertEqual(
            skillfmt.description({"title": "Ship", "repos": ["b"], "asks": ASKS[:1]}, 280),
            'Use when the user says "siteye yükle". Ship (repo b).',
        )

    def test_the_title_goes_first_then_whole_phrases(self) -> None:
        whole = skillfmt.description(FIELDS, 280)
        self.assertTrue(all(f'"{a}"' in whole for a in ASKS))
        cut = skillfmt.description(FIELDS, len(whole) - 3)
        self.assertTrue(all(f'"{a}"' in cut for a in ASKS))
        self.assertTrue(cut.endswith("…"))
        two = skillfmt.description(FIELDS, 100)
        self.assertIn('says "siteye yükle", "sayfayı yayınla".', two)
        self.assertNotIn("yeni", two)
        for limit in range(60, 280):
            text = skillfmt.description(FIELDS, limit)
            self.assertLessEqual(len(text), limit)
            self.assertEqual(text.count('"') % 2, 0)
            said = text.split('"')[1::2]
            self.assertEqual(said, ASKS[: len(said)])

    def test_a_hand_written_phrase_cannot_leave_the_string(self) -> None:
        text = procfmt.procedure_text("Ship", "2026-01-01", "abcd1234", STEPS, [], [])
        bad = text.replace("---\n\n", 'asks: [say "x"\\", ' + "y" * 90 + "]\n---\n\n", 1)
        rendered = skillfmt.render("ship", "procedures/ship.md", bad, True)
        line = next(v for v in rendered.splitlines() if v.startswith("description: "))
        self.assertEqual(json.loads(line[13:]), 'Use when the user says "say x". Ship.')


class Export(Base):
    def put_page(self, asks: list[str] | None = None, when: str = "") -> str:
        text = procfmt.procedure_text(
            "Publish the page", "2026-12-26", "abcd1234", STEPS, [], [], "session", "user",
            when, asks=asks,
        )  # fmt: skip
        self.put("procedures/page.md", text)
        return text

    def skill(self) -> str:
        skillsync.reconcile(self.cfg)
        with open(skillsync.skill_file(self.cfg, "page"), encoding="utf-8") as handle:
            return handle.read()

    def test_without_phrases_the_description_is_the_one_from_before(self) -> None:
        when = "the page changed " + "and changed again " * 9
        text = self.put_page(when=when[:195])
        fields, _ = vaultfmt.parse_frontmatter(text)
        self.assertIn(skillfmt.description(fields, 200), self.skill())
        self.set_config("[skills]\ndescription_chars = 260\n")
        self.assertIn(skillfmt.description(fields, 260), self.skill())

    def test_new_phrases_keep_the_procedure_earned(self) -> None:
        text = self.put_page()
        ok = {"sid": "s", "t": 1.0, "outcome": "ok", "how": "skill", "src": "skill"}
        procrunio.save(self.cfg, runs={"page": [{**ok, "sha": skillfmt.sha(text)}]})
        self.assertIn("disable-model-invocation: false", self.skill())
        self.put_page(ASKS)
        skill = self.skill()
        self.assertIn("disable-model-invocation: false", skill)
        self.assertIn("siteye yükle", skill)
        self.assertNotIn("changed since", skill)

    def test_doctor_accepts_phrases_in_another_language_than_the_vault(self) -> None:
        def about() -> list[str]:
            checks = json.loads(self.juno("doctor", "--json", *self.sb.install_args())[1])["checks"]
            names = ("language", "procedures", "privacy")
            return [f"{c['status']} {c['detail']}" for c in checks if c["name"] in names]

        self.put_page()
        before = about()
        self.put_page(ASKS)
        self.assertEqual(about(), before)

    def test_a_rewrite_by_the_verb_keeps_the_phrases(self) -> None:
        self.put_page(ASKS)
        self.ok("procedure", "--slug", "page", "--title", "Publish it", "--evidence", QUOTE,
                "sitectl build page.html", "sitectl publish page.html --now")  # fmt: skip
        self.assertIn(f"asks: [{', '.join(ASKS)}]", self.get("procedures/page.md"))


class SessionEnd(CardCase):
    """The session-end model names the phrases; Juno checks each against the typed prompts."""

    def setUp(self) -> None:
        super().setUp()
        self.prompt("ABC-111111 bitti, bunu siteye yükle")
        self.rel = "procedures/page.md"

    def learn(self, *items: object) -> dict[str, str]:
        for item in items:
            procflows.seen_before(self.cfg(), item)  # a new flow is written when it repeats (#131)
        raw = json.dumps({"procedures": list(items)})
        return learnio.apply(self.cfg(), self.seg(), raw, DIGEST, [])[1]

    def flow(self, *asks: str) -> dict[str, object]:
        return {
            "slug": "page", "title": "Publish the page", "steps": STEPS, "triggers": [],
            "repos": [], "asks": list(asks),
        }  # fmt: skip

    def ran(self, outcome: str = "ok") -> None:
        row = {"sid": self.seg().sid, "t": 1.0, "outcome": outcome, "how": "skill", "src": "skill"}
        sha = skillfmt.sha(self.read(self.rel))
        procrunio.save(self.cfg(), runs={"page": [{**row, "sha": sha}]})

    def asks(self) -> list[str]:
        return procfmt.asks_of(vaultfmt.parse_frontmatter(self.read(self.rel))[0])

    def test_a_new_procedure_gets_the_phrase_that_started_it(self) -> None:
        sections = self.learn(self.flow("bunu siteye yükle", "sayfayı hemen yayınla"))
        self.assertEqual(sections["procedures"], "ok")
        self.assertEqual(self.asks(), ["siteye yükle"])
        fields, _ = vaultfmt.parse_frontmatter(self.read(self.rel))
        self.assertIn('"siteye yükle"', skillfmt.description(fields, 280))

    def test_another_wording_in_a_later_session_is_added(self) -> None:
        self.learn(self.flow("siteye yükle"))
        before = self.read(self.rel)
        self.ran()
        self.prompt("şimdi canlıya gönder")
        self.assertEqual(self.learn({"slug": "page", "asks": ["canlıya gönder"]})["procedures"],
                         "ok")  # fmt: skip
        after = self.read(self.rel)
        self.assertEqual(self.asks(), ["siteye yükle", "canlıya gönder"])
        self.assertEqual(after.replace(", canlıya gönder", ""), before)

    def test_only_a_procedure_that_ran_here_gets_phrases(self) -> None:
        self.learn(self.flow())
        before = self.read(self.rel)
        for outcome in ("unused", "led", "failed"):
            self.ran(outcome)
            sections = self.learn({"slug": "page", "asks": ["siteye yükle"]})
            self.assertEqual(sections["procedures"], "dropped:asks")
        self.assertEqual(self.read(self.rel), before)

    def test_a_phrase_it_has_already_is_no_proposal(self) -> None:
        self.learn(self.flow("siteye yükle"))
        self.ran()
        raw = json.dumps({"procedures": [{"slug": "page", "asks": ["siteye yükle"]}]})
        found, sections = learnio.apply(self.cfg(), self.seg(), raw, DIGEST, [])
        self.assertEqual((sections["procedures"], found["proposed"]["procedures"]), ("none", 0))  # type: ignore[index]

    def test_refused_phrases_never_look_like_stalled_learning(self) -> None:
        row = {"t": 1.0, "sections": {"procedures": "dropped:asks"}, "proposed": {"procedures": 1}}
        self.assertEqual([c[0] for c in doctor_learning.drop_checks([row] * 5, 2.0)], ["INFO"])

    def test_the_prompt_lists_what_ran_with_its_phrases(self) -> None:
        self.learn(self.flow("siteye yükle"))
        self.assertNotIn("Ran clean", learnio.vault_state(self.cfg(), self.seg(), DIGEST))
        self.ran()
        self.assertIn("Ran clean in this segment: page (phrases: siteye yükle)",
                      learnio.vault_state(self.cfg(), self.seg(), DIGEST))  # fmt: skip

    def test_a_phrase_for_one_procedure_beside_a_new_one(self) -> None:
        self.learn(self.flow())
        self.ran()
        steps = ["Run `sitectl build page.html`", "Run `sitectl check page.html --links`"]
        new = {"slug": "links", "title": "Check the links", "steps": steps, "asks": []}
        procflows.seen_before(self.cfg(), new)
        digest = DIGEST + "sitectl check page.html --links\n"
        raw = json.dumps({"procedures": [new, {"slug": "page", "asks": ["siteye yükle"]}]})
        found, sections = learnio.apply(self.cfg(), self.seg(), raw, digest, [])
        self.assertEqual(sections["procedures"], "ok")
        self.assertEqual(sorted(found["procedures"]["written"]), ["links", "page"])  # type: ignore
        self.assertEqual(self.asks(), ["siteye yükle"])

    def test_a_damaged_state_file_counts_as_empty(self) -> None:
        self.learn(self.flow("siteye yükle"))
        key = procasks.key("siteye yükle")
        for bad in ([1], {"page": [1]}, {"page": {key: 3}}, {"page": {key: {"n": "x"}}}):
            procrunio.save(self.cfg(), asks=bad)  # type: ignore[arg-type]
            self.assertEqual(procrunio.ask_counts(self.cfg(), "page"), {})
            procrunio.count_asks(self.cfg(), self.seg(), ["page"])
            self.assertEqual(procrunio.ask_counts(self.cfg(), "page"), {key: 2})

    def test_a_phrase_is_counted_once_a_segment_and_by_hash(self) -> None:
        self.learn(self.flow("siteye yükle"))
        self.ran()
        procrunio.count_asks(self.cfg(), self.seg(), ["page"])
        procrunio.count_asks(self.cfg(), self.seg(), ["page"])
        key = procasks.key("siteye yükle")
        self.assertEqual(procrunio.ask_counts(self.cfg(), "page"), {key: 2})
        with open(procrunio.path(self.cfg()), encoding="utf-8") as handle:
            self.assertNotIn("siteye", handle.read())


class Measure(unittest.TestCase):
    """The live measurement (`tests/support/skillselect.py`), with a scripted model."""

    def test_the_arms_differ_only_in_the_description(self) -> None:
        for flow in skillselect.FLOWS.values():
            old, new = (
                skillfmt.render("x", "x", skillselect.procedure(flow, arm), True,
                                desc_chars=skillselect.CHARS[arm]).splitlines()
                for arm in skillselect.ARMS
            )  # fmt: skip
            changed = [n for o, n in zip(old, new, strict=True) if o != n]
            self.assertEqual([v.split(":")[0].strip() for v in changed],
                             ["description", "juno-sha256"])  # fmt: skip
            self.assertIn(flow.asks[-1], changed[0])
        wanted = [bool(slug) for _, slug in skillselect.PROMPTS]
        self.assertEqual((len(wanted), sum(wanted)), (20, 10))

    def test_it_scores_both_groups_and_says_whether_to_keep_the_change(self) -> None:
        slugs = dict(skillselect.PROMPTS)

        def ask(prompt: str, project: str, model: str) -> list[str]:
            slug = slugs[prompt]
            path = os.path.join(project, ".claude", "skills", f"juno-{slug}", "SKILL.md")
            if not slug or not os.path.exists(path):
                return []
            with open(path, encoding="utf-8") as handle:
                return [f"juno-{slug}"] if "the user says" in handle.read() else []

        found = skillselect.measure(ask, "m")
        self.assertEqual(found, {"old": {"hit": 0, "quiet": 10}, "new": {"hit": 10, "quiet": 10}})
        self.assertTrue(skillselect.verdict(found))
        self.assertFalse(skillselect.verdict({**found, "new": {"hit": 10, "quiet": 9}}))

    def test_it_reads_skill_calls_and_makes_none_unless_told(self) -> None:
        call = {"type": "tool_use", "name": "Skill", "input": {"skill": "juno-weekly-report"}}
        stream = json.dumps({"type": "assistant", "message": {"content": [call]}}) + "\nnoise"
        self.assertEqual(skillselect.called(stream), ["juno-weekly-report"])
        self.assertTrue(skillselect.correct(["juno-weekly-report"], "weekly-report"))
        self.assertFalse(skillselect.correct(["juno-weekly-report"], ""))
        self.assertTrue(skillselect.correct(["other"], ""))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(skillselect.main([], lambda *a: self.fail("called")), 2)
        self.assertIn("40 model calls", out.getvalue())


if __name__ == "__main__":
    unittest.main()
