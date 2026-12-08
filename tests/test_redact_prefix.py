"""#62: the `my-`/`your-` placeholder exception and the ticket shape no longer pass secrets."""

import unittest

from juno.core.redact import redact

LEAKED = (
    "API_TOKEN=my-Zq8vR2mT7xLp4NcW9sKd",
    "API_TOKEN=your-Zq8vR2mT7xLp4NcW9sKd",
    "--password my-Prod2024Secret!x",
    "API_TOKEN=ghp-1234567890123456",
    "DB_PASSWORD=a1-20240917",
)
KEPT = (
    "API_TOKEN=your-token-here",
    "API_TOKEN=my_api_key",
    "password=example-password",
    "https://u:changeme@host",
    "ticket=ABC-123",
    "TICKET=PROJ-4521",
)


class PrefixedSecrets(unittest.TestCase):
    def test_each_leak_is_redacted(self) -> None:
        for text in LEAKED:
            with self.subTest(text=text):
                out = redact(text)
                self.assertIn("[redacted", out)
                self.assertNotIn(text.split("=")[-1].split()[-1], out)

    def test_the_key_value_shape_names_the_rule(self) -> None:
        self.assertEqual(
            redact("API_TOKEN=my-Zq8vR2mT7xLp4NcW9sKd"), "API_TOKEN=[redacted:key=value]"
        )

    def test_url_password_is_redacted_and_user_and_host_stay(self) -> None:
        out = redact("https://deploy:my-Hq7vR2mT9xLp@example.com/x")
        self.assertNotIn("Hq7vR2mT9xLp", out)
        self.assertIn("deploy", out)
        self.assertIn("example.com/x", out)

    def test_placeholders_and_tickets_stay(self) -> None:
        for text in KEPT:
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)


if __name__ == "__main__":
    unittest.main()
