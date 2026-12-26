"""What a guard sees of a command: the literal text is blanked out (#119)."""

import unittest

from juno.core import patterns
from juno.core.guardview import blank, without_heredocs

GUARD = r"--include=\S*\*"


class Blank(unittest.TestCase):
    def matches(self, command: str) -> bool:
        return patterns.search(GUARD, blank(command))

    def test_an_unquoted_glob_stays_visible(self) -> None:
        for command in (
            "grep -r x --include=*.py .",
            "cd a && grep -r 'x y' --include=*.py . | sort",
            'grep -r "it\'s" --include=*.py .',
            "grep x \\\n  --include=*.py .",
            "grep --include=*'.py' .",
            "echo \\' ; grep --include=*.py .",
            "(cd a; grep --include=*.py .)",
            "for f in a b; do grep --include=*.py $f; done",
            "echo ${#x} $# a#b; grep --include=*.py .",
            "x=$((1 << 2)); grep --include=*.py .",
            "(( x = 1<<y )); grep --include=*.py .",
            "cat <<<word; grep --include=*.py .",
            "cat <<<EOF\ngrep --include=*.py .\nEOF",
            "echo ) ; grep --include=*.py .",
        ):
            self.assertTrue(self.matches(command), command)

    def test_quoted_and_escaped_text_is_blank(self) -> None:
        for command in (
            "grep -r x --include='*.py' .",
            'grep -r x --include="*.py" .',
            'grep -r x "--include=*.py" .',
            "grep -r x '--include=*.py' .",
            r"grep -r x --include=\*.py .",
            r'echo "say \"--include=*\" twice"',
            r"echo $'it\'s --include=*'",
            "echo '--include=*",
            'echo "--include=*',
            'echo "${x:---include=*}"',
            "echo ${x:-'--include=*'}",
        ):
            self.assertFalse(self.matches(command), command)

    def test_a_substitution_inside_double_quotes_is_code(self) -> None:
        self.assertTrue(self.matches('echo "found $(grep -r x --include=*.py .) here"'))
        self.assertTrue(self.matches('echo "found `grep -r x --include=*.py .` here"'))
        self.assertTrue(self.matches('echo "${x:-$(grep --include=*.py .)}"'))
        self.assertFalse(self.matches("echo \"found $(grep -r x --include='*.py' .) here\""))
        self.assertFalse(self.matches('echo "$(date) --include=*"'))
        self.assertFalse(self.matches("""echo "$(echo "--include=* ')'") --include=*" """))

    def test_comments_are_dropped(self) -> None:
        self.assertFalse(self.matches("ls # never --include=*.py"))
        self.assertTrue(self.matches("ls # don't\ngrep --include=*.py ."))

    def test_heredoc_bodies_are_blank(self) -> None:
        for command in (
            "cat > a.sh <<EOF\ngrep --include=*.py .\nEOF",
            "cat > a.sh <<'EOF'\ngrep --include=*.py . it's\nEOF",
            'cat > a.sh <<"EOF"\ngrep --include=*.py .\nEOF\nls',
            "cat > a.sh <<\\EOF\ngrep --include=*.py .\nEOF\nls",
            "cat > a.sh <<-EOF\n\tgrep --include=*.py .\n\tEOF\nls",
            "cat <<A <<'B'\n--include=*\nA\n--include=*\nB\nls",
            "cat <<EOF\n--include=* without an end",
            "cat <<EOF\n EOF\n--include=*\nEOF",
            'git commit -m "$(cat <<\'EOF\'\nuse --include=* "never"\nEOF\n)"',
        ):
            self.assertFalse(self.matches(command), command)

    def test_a_body_after_a_closed_substitution_is_blank(self) -> None:
        for command in (
            "x=$(cat <<EOF)\n--include=*.py\nEOF",
            "(cat <<EOF) > f\n--include=*.py\nEOF",
            'x="$(cat <<EOF)"\n--include=*.py\nEOF',
            "cat <<!\n--include=*.py\n!",
            "cat <<$EOF\n--include=*.py\n$EOF",
        ):
            self.assertFalse(self.matches(command), command)
            self.assertTrue(self.matches(command + "\ngrep --include=*.py ."), command)

    def test_a_comment_inside_backticks_ends_with_them(self) -> None:
        self.assertFalse(self.matches("ls `# --include=*.py`"))
        self.assertTrue(self.matches("ls `# c` ; grep --include=*.py ."))

    def test_heredoc_bodies_can_be_taken_out(self) -> None:
        for command, left in (
            ("cat <<A <<-'B' | wc\n1\nA\n\t2\n\tB\nls", "cat <<A <<-'B' | wc\n\n\nls"),
            ("x=$(cat <<EOF)\nbody\nEOF\nls", "x=$(cat <<EOF)\n\nls"),
            ("cat <<EOF\nno end", "cat <<EOF\n"),
            ("echo '<<EOF'\nls", "echo '<<EOF'\nls"),
            ("cat <<<word\nls", "cat <<<word\nls"),
        ):
            self.assertEqual(without_heredocs(command), left)

    def test_the_code_around_a_heredoc_stays(self) -> None:
        for command in (
            "cat <<EOF | grep --include=*.py\ntext\nEOF",
            "cat <<EOF\ndon't\nEOF\ngrep --include=*.py .",
            "cat <<A <<-'B'\nx\nA\n\ty\"\n\tB\ngrep --include=*.py .",
            "git commit -m \"$(cat <<'EOF'\nit's\nEOF\n)\" && grep --include=*.py .",
        ):
            self.assertTrue(self.matches(command), command)

    def test_the_line_after_a_heredoc_starts_a_line(self) -> None:
        self.assertTrue(patterns.search("^grep", blank("cat <<EOF\nx\nEOF\ngrep a b")))

    def test_the_quotes_stay_so_a_pattern_can_ask_for_them(self) -> None:
        self.assertEqual(blank("grep --include='*.py' \"\""), "grep --include='_' \"\"")

    def test_deep_nesting_and_long_commands_do_not_raise(self) -> None:
        self.assertEqual(blank("$(" * 5000), "")
        self.assertLessEqual(len(blank("a" * 50000)), patterns.SCAN_CHARS)
        for text in ("", "'", '"', "`", "$", "$(", "${", "<<", "\\", "$'", "<<'", "(", ")", "#"):
            blank(text)


if __name__ == "__main__":
    unittest.main()
