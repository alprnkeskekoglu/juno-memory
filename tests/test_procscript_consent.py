"""#133: whose word stores a script, on which machine it counts, and what is never written through."""

import math
import os
import re
import shutil
import time
import unittest

from juno.adapters import procscripts, skillsync, store
from juno.core import procscript, skillfmt
from tests.test_procscript import AGREE, WORDS, Case, proc
from tests.test_procscript_text import STEPS


class Consent(Case):
    def shown(self) -> str:
        self.three()
        sha = re.search(r"--accept (\w+)", self.script())
        assert sha
        return sha[1]

    def test_words_typed_before_the_draft_accept_nothing(self) -> None:
        self.three()
        self.prompt(AGREE, "pid0008")
        sha = self.shown()
        draft = procscripts.draft_path(self.cfg, "page")
        os.utime(draft, (os.path.getmtime(draft) + 5,) * 2)
        out = self.refused("procedures", "script", "page", "--accept", sha, "--evidence", AGREE)
        self.assertIn("after the draft of page was shown", out)
        self.assertFalse(self.in_vault())

    def refuse(self, *texts: str) -> None:
        sha = self.shown()
        for n, text in enumerate(texts):
            with self.subTest(text):
                self.says(text, f"pid{n}")
                self.refused("procedures", "script", "page", "--accept", sha, "--evidence", text)
                self.assertFalse(self.in_vault())

    def test_words_that_do_not_name_it_accept_nothing(self) -> None:
        self.refuse("please look at the failing login tests", "yes, that looks fine to me, go on")

    def test_words_that_decline_it_accept_nothing(self) -> None:
        self.refuse(
            "do not accept the script, I want the steps", "what does the script do in step 3?",
            "No. Do not accept the script for page", "bu beti\u011fi istemiyorum, ad\u0131mlar kals\u0131n",
        )  # fmt: skip

    def test_not_now_a_question_and_a_turkish_no_accept_nothing(self) -> None:
        """The rule for these is in `core/guardconsent.py`, shared with the guards."""
        for text in (
            "page \u00b7 Not now, show the script later", "page \u00b7 \u015eimdi de\u011fil, betik sonra",
            "should I accept the script for page?", "page beti\u011fi aktif olmas\u0131n l\u00fctfen",
            "beti\u011fi kabul etmiyorum, ad\u0131mlar kals\u0131n", "the script is far too long for my taste",
        ):  # fmt: skip
            self.refuse(text)

    def test_whatever_is_typed_next_ends_it(self) -> None:
        for later in ("no, do not accept the script after all", "hang on", "run the tests"):
            sha = self.shown()
            self.says(AGREE)
            self.says(later)
            out = self.refused("procedures", "script", "page", "--accept", sha, "--evidence", AGREE)
            self.assertIn("one option being `page \u00b7 Accept the script`", out)

    def test_the_words_serve_once(self) -> None:
        sha = self.shown()
        self.says(AGREE)
        self.script("--accept", sha, "--evidence", AGREE)
        draft = procscripts.draft_path(self.cfg, "page")
        self.assertFalse(os.path.exists(draft))
        self.script("--remove", "--evidence", AGREE)
        self.assertFalse(os.path.exists(draft))
        out = self.refused("procedures", "script", "page", "--accept", sha, "--evidence", AGREE)
        self.assertIn("no draft", out)
        self.assertIn(sha, self.script())
        self.refused("procedures", "script", "page", "--accept", sha, "--evidence", AGREE)
        self.assertFalse(self.in_vault())

    def test_removing_a_stored_script_drops_a_newer_draft(self) -> None:
        self.accepted()
        self.script()
        self.script("--remove", "--evidence", WORDS)
        self.assertFalse(os.path.exists(procscripts.draft_path(self.cfg, "page")))

    def test_a_word_of_the_day_or_a_stop_since_accepts_nothing(self) -> None:
        self.refuse(
            "I want a script for that please", "ok now the page please, and go on",
            "please open the page and accept it",
        )  # fmt: skip
        for later in ("stop, not yet", "hay\u0131r, vazge\u00e7tim"):
            sha = self.shown()
            self.says(AGREE)
            self.says(later)
            self.refused("procedures", "script", "page", "--accept", sha, "--evidence", AGREE)

    def test_a_condition_added_to_the_steps_ends_the_export(self) -> None:
        self.accepted()
        step = "3. " + STEPS[2] + "\n"
        text = self.get("procedures/page.md")
        self.assertIn(step, text)
        more = step + "\nIf the size is over 2 MB, stop and ask the user.\n\n"
        self.put("procedures/page.md", text.replace(step, more))
        skillsync.reconcile(self.cfg)
        self.assertEqual(self.row()["script"], "stale")
        self.assertNotIn("run as one command", self.skill())

    def test_with_another_draft_open_the_words_need_the_name(self) -> None:
        sha, words = self.shown(), "yes, I accept the script"
        self.put("procedures/other.md", proc())
        other = procscripts.draft_path(self.cfg, "other")
        with open(other, "w", encoding="utf-8") as handle:
            handle.write("draft")
        self.says(words)
        self.refused("procedures", "script", "page", "--accept", sha, "--evidence", words)
        self.assertEqual(procscripts.alone_since(self.cfg, "page"), math.inf)
        time.sleep(0.01)
        os.remove(other)  # the earlier words may have meant that one
        self.refused("procedures", "script", "page", "--accept", sha, "--evidence", words)
        time.sleep(0.01)
        self.says(words)
        self.script("--accept", sha, "--evidence", words)
        self.assertTrue(self.in_vault())

    def test_words_in_english_and_turkish_and_a_chosen_answer_accept_it(self) -> None:
        for n, text in enumerate((AGREE, "page \u00b7 beti\u011fi kabul ediyorum")):
            sha = self.shown()
            self.says(text, f"pid{n}")
            self.script("--accept", sha, "--evidence", text)
            self.assertTrue(self.in_vault(), text)
            self.script("--remove", "--evidence", WORDS)
        sha = self.shown()
        self.says("hm, let me think about that", "pid9")
        self.answer(AGREE)
        self.script("--accept", sha, "--evidence", AGREE)
        self.assertTrue(self.in_vault())

    def test_a_question_before_the_chosen_answer_does_not_stand_in_its_way(self) -> None:
        sha = self.shown()
        self.says("what does the script do in step 3?")
        self.answer(AGREE)
        self.script("--accept", sha, "--evidence", AGREE)
        self.assertTrue(self.in_vault())

    def test_a_draft_shown_again_keeps_its_time(self) -> None:
        sha = self.shown()
        self.says(AGREE)
        self.script()
        self.script("--accept", sha, "--evidence", AGREE)


class Machine(Case):
    def exported(self, slug: str = "page") -> bool:
        root = skillsync.root(self.cfg)
        return os.path.exists(os.path.join(root, f"juno-{slug}", "scripts", f"{slug}.py"))

    def test_a_pair_made_by_hand_is_not_exported(self) -> None:
        span = procscript.windows(STEPS)[0]
        text = procscript.text_of(span)
        self.put("procedures/page.py", text)
        self.put("procedures/page.md", proc(script=skillfmt.sha(text)))
        skillsync.reconcile(self.cfg)
        self.assertFalse(self.exported())
        self.assertNotIn("run as one command", self.skill())
        self.assertIn("was not accepted on this machine", self.details()[0][1])

    def test_a_restored_vault_asks_once_and_needs_no_new_runs(self) -> None:
        self.accepted()
        for name in ("procedures.json", "scripts/accepted.json"):
            os.remove(os.path.join(self.cfg.state, name))
        skillsync.reconcile(self.cfg)
        self.assertFalse(self.exported())
        self.assertEqual(self.row()["script"], "unaccepted")
        self.accept()
        self.assertTrue(self.exported())
        self.assertEqual(self.details(), [])

    def test_the_accepted_shas_are_private_and_a_broken_file_accepts_nothing(self) -> None:
        self.accepted()
        path = procscripts.accepted_path(self.cfg)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        for text in ("{", "[]", '{"page": 1}', "[" * 200_000):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertEqual(self.row()["script"], "unaccepted", text)


class Links(Case):
    def test_a_linked_vault_script_is_named_with_what_clears_it(self) -> None:
        self.accepted()
        path, real = self.vp("procedures/page.py"), os.path.join(self.sb.root, "real.py")
        os.rename(path, real)
        os.symlink(real, path)
        self.assertEqual(self.row()["script"], "linked")
        ((_, detail),) = self.details()
        self.assertIn("delete the link yourself", detail)
        self.assertNotIn("--remove", detail)
        before = self.get("procedures/page.md")
        self.refused("procedures", "script", "page", "--remove", "--evidence", WORDS)
        self.assertEqual(self.get("procedures/page.md"), before)  # not half done
        os.remove(path)
        self.script("--remove", "--evidence", WORDS)
        self.assertEqual(self.details(), [])

    def test_nothing_is_written_or_removed_through_a_linked_skill_folder(self) -> None:
        self.accepted()
        folder = os.path.join(skillsync.root(self.cfg), "juno-page")
        mine = os.path.join(self.sb.root, "mine")
        os.makedirs(os.path.join(mine, "scripts"))
        for name in ("SKILL.md", "scripts/page.py"):
            with open(os.path.join(mine, name), "w", encoding="utf-8") as handle:
                handle.write("my own\n")
        shutil.rmtree(folder)
        os.symlink(mine, folder)

        def kept() -> None:
            for name in ("SKILL.md", "scripts/page.py"):
                self.assertEqual(store.read_text(os.path.join(mine, name)), "my own\n")

        skillsync.reconcile(self.cfg)
        kept()
        out = self.juno("doctor", *self.sb.install_args())[1]
        self.assertIn("or that are links, block these procedures: juno-page", out)
        self.ok("procedures", "archive", "page", "--evidence", WORDS)
        kept()
        data = skillsync.load(self.cfg)
        data["skills"]["page"] = {"sha": "x", "dir": "juno-page", "script": "y"}  # still listed
        skillsync.save(self.cfg, data)
        skillsync.reconcile(self.cfg)
        kept()
        self.assertTrue(os.path.islink(folder))


del Case

if __name__ == "__main__":
    unittest.main()
