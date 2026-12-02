import unittest

from juno.core import privacy
from juno.core.errors import Refused
from juno.core.redact import find_secrets, redact

SECRET = "hunter2secret"
DISCORD = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 68


class Shapes(unittest.TestCase):
    def test_each_is_found_and_masked(self) -> None:
        cases = {
            f"password=`{SECRET}`": SECRET,
            "Token: `abc123def456`": "abc123def456",
            f"şifre={SECRET}": SECRET,
            f"parola: {SECRET}": SECRET,
            f"parolası: {SECRET}": SECRET,
            f"dbPassword={SECRET}": SECRET,
            f"stripeSecretKey: {SECRET}": SECRET,
            f"SIGNING_KEY={SECRET}": SECRET,
            f"ENCRYPTION_KEY={SECRET}": SECRET,
            f"masterKey: {SECRET}": SECRET,
            f"Authorization: apikey {SECRET}": SECRET,
            f"mysql --password {SECRET}": SECRET,
            f"gh auth login --token {SECRET}": SECRET,
            "AccountKey=abcd1234efgh5678ijkl==;EndpointSuffix=x": "abcd1234efgh5678ijkl",
            "SharedAccessKey=abcd1234efgh5678ijkl==": "abcd1234efgh5678ijkl",
            "https://a.blob.core.windows.net/c?sv=1&sig=abcd1234efgh5678%2Bxyz&se=2": "abcd1234efgh",
            DISCORD: "a" * 68,
            "glpat-" + "a" * 20: "a" * 20,
            "pscale_tkn_" + "a" * 32: "a" * 32,
            "hf_" + "a" * 34: "a" * 34,
            "postgres://user:pass@host/db": "pass",
            'password="abc123,def456ghi"': "def456ghi",
        }
        for text, value in cases.items():
            self.assertTrue(find_secrets(text), text)
            self.assertNotIn(value, redact(text), text)
            with self.assertRaises(Refused):
                privacy.check(text, "note")

    def test_text_stays_clean(self) -> None:
        for text in (
            "set `DB_PASSWORD` in the env",
            "API key: `OPENAI_API_KEY` okunur",
            "token=`OPENAI_API_KEY_FOR_PROD`",
            "token=<token>",
            "token=${TOKEN}",
            "token=xxx",
            "password=***",
            "password=changeme",
            "token=xxxxxxxxxxxxxxxxxxxxxxxx",
            "token=[redacted:key=value]",
            "şifre değiştirildi",
            "parola sıfırlandı",
            "parola: sıfırlandı",
            "the --password flag",
            "--password-file x1234567890abc",
            "--max-tokens 1234567890123",
            "maxTokens=1234567890123",
            "passwordHash=abcdefghij1234567890",
            "SharedAccessKeyName=abcdefghij1234567890",
            "https://user:${PASS}@host/db",
            "https://example.com:8080/path",
            "https://a.example/c?sig=short",
            "Authorization: apikey <value>",
        ):
            self.assertEqual(find_secrets(text), [], text)


if __name__ == "__main__":
    unittest.main()
