"""Provider tokens and `curl -u` credentials that used to pass the secret filter."""

import unittest

from juno.core import privacy
from juno.core.redact import find_secrets, redact

TAIL = "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5oQ7sU9wY1"
TOKENS = {
    "groq": "gsk_" + TAIL,
    "xai": "xai-" + TAIL,
    "replicate": "r8_" + TAIL[:37],
    "nvidia": "nvapi-" + TAIL,
    "dockerhub": "dckr_pat_" + TAIL[:27],
    "supabase": "sbp_" + "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0",
}


class Providers(unittest.TestCase):
    def test_each_token_is_masked_and_flagged(self) -> None:
        for kind, token in TOKENS.items():
            with self.subTest(kind=kind):
                text = f"ran it with {token} today"
                self.assertEqual(redact(text), f"ran it with [redacted:{kind}] today")
                self.assertIn(kind, find_secrets(text))
                self.assertEqual(privacy.scan(text, ()), "secret")

    def test_lookalike_words_stay(self) -> None:
        for text in ("the gsk_ prefix", "xai-grok is a model", "r8_short", "sbp_notahexvalue"):
            self.assertEqual(redact(text), text)


class CurlUser(unittest.TestCase):
    def test_the_password_is_masked_and_the_user_stays(self) -> None:
        for text in (
            "curl -u deploy:Hq7vR2mT9xLp https://api.example.com",
            "curl --user=deploy:Hq7vR2mT9xLp https://api.example.com",
            "curl -H \"X-Key: 'abc'\" -u deploy:Hq7vR2mT9xLp https://api.example.com",
        ):
            with self.subTest(text=text):
                out = redact(text)
                self.assertNotIn("Hq7vR2mT9xLp", out)
                self.assertIn("deploy:[redacted:curl-user]", out)

    def test_placeholders_and_other_commands_stay(self) -> None:
        for text in (
            "curl -u deploy:changeme https://x",
            "curl -u deploy https://x",
            "git push -u origin:main",
            "sort -u a:b",
        ):
            self.assertEqual(redact(text), text)


if __name__ == "__main__":
    unittest.main()
