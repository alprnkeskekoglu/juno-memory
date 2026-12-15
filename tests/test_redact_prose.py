"""A secret name followed by `: ` and a plain word that opens a sentence is prose, not a secret
(upstream #1530); `=` and token-shaped values are still secrets."""

import unittest

from juno.core import privacy
from juno.core.errors import Refused
from juno.core.redact import find_secrets, redact

PROSE = (
    "token: yenilenemeyeceğinden oturum düştü",
    "şifre: değiştirilemeyeceğinden dolayı eski yöntem kaldı",
    "the token: internationalization is the hard part",
    "Parola: Değiştirilemeyeceğinden ötürü eski kaldı",
)
SECRETS = (
    "api_key=sk-abc123def456ghi789",
    "password: rotated2024 last week",
    "token=internationalization",
    "token: internationalization",
    "token: 'internationalization' is set",
    "token: XkqPzLmWnRtYvBcDfGhJ expires soon",
    "token: QWERTYUIOPASDFGHJKLZX expires soon",
    "token: internationalization2024 is set",
    "password: hunter2hunter2 was leaked",
)


class Prose(unittest.TestCase):
    def test_a_sentence_after_the_colon_is_not_a_secret(self) -> None:
        for text in PROSE:
            self.assertEqual(find_secrets(text), [], text)
            self.assertEqual(redact(text), text)
            self.assertEqual(privacy.check(text, "note"), text)

    def test_values_shaped_like_secrets_are_still_found(self) -> None:
        for text in SECRETS:
            self.assertEqual(find_secrets(text), ["key=value"], text)
            self.assertIn("[redacted:key=value]", redact(text), text)
            with self.assertRaises(Refused):
                privacy.check(text, "note")


if __name__ == "__main__":
    unittest.main()
