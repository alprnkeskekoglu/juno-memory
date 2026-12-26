"""Command samples show the form of a command and none of its secrets (#128)."""

import time
import unittest

from juno.core import guardreplay, patterns
from juno.core.commandmask import mask
from tests.support import slack, timing
from tests.support.guardcase import WRONG

S = "hunter2"
HIDDEN = {
    # assignments
    f"PGPASSWORD={S} psql -h db": "PGPASSWORD=[masked] psql -h db",
    f"export API_KEY={S}; ls": "export API_KEY=[masked]; ls",
    f"MY_SECRET='{S} two' make": "MY_SECRET=[masked] make",
    f'DB_PASS="{S} \\" two"&& make': "DB_PASS=[masked]&& make",
    f"GH_TOKEN={S}'a b'\"c d\" make": "GH_TOKEN=[masked] make",
    f"AWS_CREDENTIALS={S}\\ two make": "AWS_CREDENTIALS=[masked] make",
    f"NPM_AUTH={S}|cat": "NPM_AUTH=[masked]|cat",
    f"MYSQL_PWD={S} mysql": "MYSQL_PWD=[masked] mysql",
    f"ACCESS_KEY={S} APIKEY={S} x": "ACCESS_KEY=[masked] APIKEY=[masked] x",
    f"PASSWD='{S}": "PASSWD=[masked]",
    f"PASS='${S}' x": "PASS=[masked] x",
    f"TOKEN=${{T:-{S}}} x": "TOKEN=[masked] x",
    f"docker run -e 'DB_PASSWORD={S} two' img": "docker run -e 'DB_PASSWORD=[masked]' img",
    f"bash -c 'PASS={S} make -j'": "bash -c 'PASS=[masked] make -j'",
    f"bash -c \"PASS='{S} two' make\"": 'bash -c "PASS=[masked] make"',
    f'bash -c "PASS=\\"{S} two\\" make"': 'bash -c "PASS=[masked] make"',
    f"java -Dstore.password={S} -jar a.jar": "java -Dstore.password=[masked] -jar a.jar",
    f"curl -d 'user=a&password={S}' u | cat": "curl -d 'user=a&password=[masked]' u | cat",
    f"curl 'https://h/x?token={S}' | cat": "curl 'https://h/x?token=[masked]' | cat",
    f"""curl -d '{{"user": "a", "password": "{S}"}}' u""": (
        """curl -d '{"user": "a", "password": [masked]}' u"""
    ),
    f"""curl -d '{{"tokens": ["{S}", "b"], "n": 1}}' u""": (
        """curl -d '{"tokens": [masked], "n": 1}' u"""
    ),
    f"""curl -d "{{\\"secret\\": \\"{S} x\\"}}" u""": ("""curl -d "{\\"secret\\": [masked]}" u"""),
    # flags
    f"tool --password {S} run": "tool --password [masked] run",
    f"tool --password={S} run": "tool --password=[masked] run",
    f"tool --token '{S} x' run": "tool --token [masked] run",
    f"tool --client-secret={S}": "tool --client-secret=[masked]",
    f"tool --api-key {S} --x": "tool --api-key [masked] --x",
    f'tool "--password={S} two" run': 'tool "--password=[masked]" run',
    f"mysql -uroot -p{S} db": "mysql -uroot -p[masked] db",
    f"mysql -uroot '-p{S} x' db": "mysql -uroot '-p[masked]' db",
    f"mysqldump -p'{S} x' db > f": "mysqldump -p[masked] db > f",
    f"mariadb -h h -p{S}; cp -p a b": "mariadb -h h -p[masked]; cp -p a b",
    f"sshpass -p {S} ssh h": "sshpass -p [masked] ssh h",
    f"sshpass -p'{S}' ssh h": "sshpass -p[masked] ssh h",
    f'ssh h "mysql -p{S} db"': 'ssh h "mysql -p[masked] db"',
    f"docker login -u me -p {S} host": "docker login -u me -p [masked] host",
    f"redis-cli -a {S} get x": "redis-cli -a [masked] get x",
    # curl, headers, URLs
    f"curl -u me:{S} https://h": "curl -u me:[masked] https://h",
    f"curl -sSu 'me:{S} x' https://h": "curl -sSu 'me:[masked]' https://h",
    f"curl --user me:{S} \\\n https://h": "curl --user me:[masked] \\\n https://h",
    f"curl -b session={S} u": "curl -b [masked] u",
    f"curl --cookie 'a=1; b={S}' u": "curl --cookie [masked] u",
    f"curl -H 'Cookie: a=1; session={S}' u": "curl -H 'Cookie: [masked]' u",
    f'curl -H "Authorization: Bearer {S}" u': 'curl -H "Authorization: Bearer [masked]" u',
    f"curl -H 'Authorization: {S} x' u": "curl -H 'Authorization: [masked]' u",
    f"curl -H X-Api-Key:{S} u": "curl -H X-Api-Key:[masked] u",
    f"< Set-Cookie: s={S}; Path=/": "< Set-Cookie: [masked]",
    f"psql postgres://me:{S}@h/db": "psql postgres://me:[masked]@h/db",
    f"psql postgres://me:{S}/@x@h/db": "psql postgres://me:[masked]@h/db",
    f"redis-cli -u redis://:{S}@h": "redis-cli -u redis://:[masked]@h",
}
STAYS = (
    WRONG,
    "git log --author=x",
    "git log --author x --oneline",
    "cp -p a b",
    "mkdir -p x/y",
    "ssh -p 22 host ls",
    "docker run -p 8080:80 img",
    "mysql -u root -P 3306 db",
    "mysql -p db",
    "python3 -m pytest tests/test_tokens.py -k 'auth and pass'",
    'git commit -m "auth: keep the token in the header"',
    "tool --no-password run",
    "tool --max-tokens 100 --token-file t.txt --password-stdin < f",
    "curl -b cookies.txt -u me https://h:8080/a/b",
    "curl https://h:8080/x/@me",
    "grep -rn 'password' src | head",
    "sort -u a; tar -xf b; echo a:b",
    "PASSWORD= make",
)
REFERENCES = (
    "PASSWORD=$PW make",
    'TOKEN="${TOKEN}" make',
    "TOKEN=$(cat t.txt) make",
    'TOKEN="$(pass show (x) y)" make',
    "TOKEN=`cat t.txt` make",
    "tool --token $TOKEN --password=$PW",
    'curl -H "Authorization: Bearer $TOKEN" u',
    "curl -u me:$PW u",
    'curl -u "$ME:$PW" u',
    "mysql -p$PW db",
    "psql postgres://me:$PW@h/db",
)


class Mask(unittest.TestCase):
    def test_secrets_are_hidden_and_the_form_stays(self) -> None:
        for command, shown in HIDDEN.items():
            with self.subTest(command):
                self.assertEqual(mask(command), shown)

    def test_harmless_commands_stay_readable(self) -> None:
        for command in STAYS:
            with self.subTest(command):
                self.assertEqual(mask(command), command)

    def test_a_reference_shows_no_secret_and_stays(self) -> None:
        for command in REFERENCES:
            with self.subTest(command):
                self.assertEqual(mask(command), command)

    def test_masking_twice_changes_nothing(self) -> None:
        for command in HIDDEN:
            once = mask(command)
            self.assertEqual(mask(once), once)

    def test_a_sample_hides_them_together_with_what_redact_finds(self) -> None:
        for command in HIDDEN:
            shown = guardreplay.sample(f"{command}\n{WRONG}")
            self.assertNotIn(S, shown, command)
        for size in (190, patterns.SCAN_CHARS - 12):
            shown = guardreplay.sample(f"{' ' * size}x; PASS={S} {WRONG}")
            self.assertNotIn("hun", shown)
        shown = guardreplay.sample("echo " + "a " * 92 + f"; PASS={S} x")
        self.assertNotIn("hun", shown)

    def test_broken_input_does_not_raise(self) -> None:
        for text in ("", "PASS=", "PASS='", 'PASS="\\', "PASS=$(", "PASS=`", "mysql -p", "curl -u",
                     "Cookie:", "://:", "sshpass -p ", "'PASS=", "\\", "TOKEN=\\"):  # fmt: skip
            mask(text)

    @timing
    def test_long_odd_input_stays_fast(self) -> None:
        for piece in ("pass", "PASS=", "PASS='", '"PASS=', "PASS=$(", "PASS=`", "PASS=${", "://a:",
                      "--a_b-", "--token $(", "mysql -p", "curl -u a:", "$(", "'Cookie: ",
                      "Cookie: ", '"token"', '"token":[', "x-key"):  # fmt: skip
            text = ('"' + piece * patterns.SCAN_CHARS)[: patterns.SCAN_CHARS]
            started = time.perf_counter()
            mask(text)
            self.assertLess(time.perf_counter() - started, slack(1.5), piece)


if __name__ == "__main__":
    unittest.main()
