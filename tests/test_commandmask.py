"""Command samples show the form of a command and none of its secrets (#128)."""

import re
import time
import unittest

from juno.adapters import procrunio
from juno.core import digest, guardreplay, maskforms, patterns
from juno.core.commandmask import mask
from juno.core.ledger import Segment
from juno.core.redact import redact
from tests.support import slack, timing
from tests.support.bashlog import bash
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
    # names and places a second review found
    f"pw={S}; DB_PW={S} tool": "pw=[masked]; DB_PW=[masked] tool",
    f"SIFRE={S} \u015fifre={S} parola={S} tool": (
        "SIFRE=[masked] \u015fifre=[masked] parola=[masked] tool"
    ),
    f'tok={S}; curl -H "x: $tok" u': 'tok=[masked]; curl -H "x: $tok" u',
    f"curl 'http://h/?key={S}&a=1'": "curl 'http://h/?key=[masked]&a=1'",
    f"aws configure set aws_secret_access_key {S} --profile p": (
        "aws configure set aws_secret_access_key [masked] --profile p"
    ),
    f"npm config set //r/:_authToken {S}": "npm config set //r/:_authToken [masked]",
    f"echo {S} | docker login -u me --password-stdin h": (
        "echo [masked] | docker login -u me --password-stdin h"
    ),
    f"echo -n '{S} x' | sudo -S ls | cat": "echo -n [masked] | sudo -S ls | cat",
    f"printf '%s' {S} | base64 -d | gh auth login --with-token": (
        "printf [masked] | base64 -d | gh auth login --with-token"
    ),
    f"read DB_TOKEN <<< {S}; ls": "read DB_TOKEN <<< [masked]; ls",
    f"gh secret set FOO --body {S} -R a/b": "gh secret set FOO --body [masked] -R a/b",
    f"gh secret set FOO -b'{S} x'": "gh secret set FOO -b[masked]",
    f"psql -c \"ALTER USER a WITH PASSWORD '{S}'\" db": (
        'psql -c "ALTER USER a WITH PASSWORD [masked]" db'
    ),
    f"mysql -e \"CREATE USER a IDENTIFIED BY '{S}'; x\"": (
        'mysql -e "CREATE USER a IDENTIFIED BY [masked]; x"'
    ),
    f"zip -r -P {S} a.zip a": "zip -r -P [masked] a.zip a",
    f"7z a -p{S} a.7z": "7z a -p[masked] a.7z",
    f"openssl rsa -passin pass:{S} -in k": "openssl rsa -passin pass:[masked] -in k",
    f"ldapsearch -x -w {S}": "ldapsearch -x -w [masked]",
    f"smbclient -U me%{S} //h/x": "smbclient -U me%[masked] //h/x",
    f"htpasswd -bc f me {S}": "htpasswd -bc f me [masked]",
    f"vault login {S}": "vault login [masked]",
    f"kubectl create secret generic a --from-literal=x={S}": (
        "kubectl create secret generic a --from-literal=x=[masked]"
    ),
    f"fly secrets set FOO={S} BAR={S}": "fly secrets set FOO=[masked] BAR=[masked]",
    f"set -x TOKEN {S}": "set -x TOKEN [masked]",
    f'if [ "$TOKEN" = {S} ]; then x; fi': 'if [ "$TOKEN" = [masked] ]; then x; fi',
    f"echo 'password: {S}' > a.yml": "echo 'password: [masked]' > a.yml",
    f"printf 'machine h login me password {S}' > n": (
        "printf 'machine h login me password [masked]' > n"
    ),
    f"git clone https://{S}@h/x": "git clone https://[masked]@h/x",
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
    # programs with an option or an argument of their own for it
    f"mongosh -u a -p {S}": "mongosh -u a -p [masked]",
    f"az login --service-principal -u a -p {S} --tenant t": (
        "az login --service-principal -u a -p [masked] --tenant t"
    ),
    f"helm registry login -u a -p {S} h && ls -p": "helm registry login -u a -p [masked] h && ls -p",
    f"twine upload -u a -p{S} dist/x": "twine upload -u a -p[masked] dist/x",
    f"keytool -list -storepass {S} -v": "keytool -list -storepass [masked] -v",
    f"jarsigner -keypass {S} x": "jarsigner -keypass [masked] x",
    f"security add-generic-password -a me -w {S} -U": (
        "security add-generic-password -a me -w [masked] -U"
    ),
    f"security unlock-keychain -p '{S} x' k": "security unlock-keychain -p [masked] k",
    f"sqlcmd -S h -P {S}": "sqlcmd -S h -P [masked]",
    f"sqlplus scott/{S}@db": "sqlplus scott/[masked]",
    f"lftp -u me,{S} h": "lftp -u me,[masked] h",
    f"smbclient //h/s {S} -U me": "smbclient //h/s [masked] -U me",
    f"net use x: \\\\h\\s {S} /user:me": "net use x: \\\\h\\s [masked] /user:me",
    f"ssh-keygen -t rsa -N '{S}' -f k": "ssh-keygen -t rsa -N [masked] -f k",
    f"nmcli dev wifi connect x password {S}": "nmcli dev wifi connect x password [masked]",
    f"wpa_passphrase 'my net' {S}": "wpa_passphrase 'my net' [masked]",
    f"rabbitmqctl change_password me {S}": "rabbitmqctl change_password me [masked]",
    f"rabbitmqctl add_user me {S}": "rabbitmqctl add_user me [masked]",
    f"plink -pw {S} h": "plink -pw [masked] h",
    f"mc alias set m http://h KEY {S}": "mc alias set m http://h KEY [masked]",
    f"rclone config create x s3 secret_access_key {S}": (
        "rclone config create x s3 secret_access_key [masked]"
    ),
    f"""osascript -e 'do shell script "x" password "{S}"'""": (
        """osascript -e 'do shell script "x" password [masked]'"""
    ),
    f"vault kv put secret/x value={S}": "vault kv put secret/x value=[masked]",
    f"http -a me:{S} GET x": "http -a me:[masked] GET x",
    f"curl --oauth2-bearer {S} x": "curl --oauth2-bearer [masked] x",
    f"curl 'https://h/x?sig={S}'": "curl 'https://h/x?sig=[masked]'",
    f"JWT={S} PIN={S} bearer={S} x": "JWT=[masked] PIN=[masked] bearer=[masked] x",
    f"""python -c "get(u, auth=('me', '{S}'))\"""": """python -c "get(u, auth=('me', [masked]))\"""",
    f"""mysql -e "SET PASSWORD FOR a = PASSWORD('{S}')\"""": (
        """mysql -e "SET PASSWORD FOR a = PASSWORD([masked])\""""
    ),
    f"""mysql -e "SET PASSWORD = '{S}'\"""": """mysql -e "SET PASSWORD = [masked]\"""",
}
STAYS = (
    "mongosh -p --host h; keytool -list -v; az account show; ls -p x",
    "ssh-keygen -N '' -f k; security find-generic-password -s x -w | pbcopy",
    "security add-generic-password -a me -w -U; sqlcmd -E -Q 'select 1'; sqlplus /nolog @a/b.sql",
    "smbclient //h/s -N; net use; lftp -u me h; vault kv get secret/x; http GET https://h/a",
    "pinned=1 opinion=2 x; PINS=3 y; nmcli dev status; rclone copy a b; git log --signature",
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
    "git clone ssh://git@h/x && npm i https://h/@scope/x",
    "git config user.name x; set -e; set -x; aws s3 cp a b",
    "echo done | sudo tee f | cat; echo a | grep b",
    "cat <<< 'some words' | sort --key=2 -k 1",
    "docker login -u me h; zip -r a.zip a; openssl x509 -in c -key k",
    "psql -c \"SELECT 'password' FROM a WHERE b = 'x'\"",
    "grep -rn 'password:' src; monkey=1 turkey=2 tool",
    "echo x | head; 7z x a.7z; vault login -method=oidc",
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


SIZE = 100_000
ODD = (
    "pass", "PASS=", "PASS='", "PASS=$(", "PASS=`", "PASS=${", "a_", "--a_b-", "--token $(", "x-a-",
    "Cookie: ", "'Cookie: ", '"token"', '"token":[', "://", "://a:", "://a@", "https://", "mysql -p",
    "curl -u a:", "$(", "echo ", "echo a|", "printf a | sudo ", "<<< a", "read TOKEN <<< a ", "sudo ",
    "alter user ", "identified with ", "set password ", "setenv TOKEN ", "login a password ",
    "$TOKEN = ", "password: ", "htpasswd -b a b ", "aws configure set token ", "kubectl secret ",
    "a secrets set ", "gh secret set ", "\\", " ", "mc alias set a b ", "sqlplus a/", "keytool -pass ",
    "auth=('", "wpa_passphrase 'a", "net use \\\\a ", "smbclient //a ", "set password = password(",
)  # fmt: skip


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
            self.assertEqual(redact(once), once)  # the digest is redacted once more as a whole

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

    def test_the_digest_shows_no_command_with_its_secret(self) -> None:
        lines: list[str] = []
        for n, (command, failed) in enumerate(
            (
                (f"PGPASSWORD={S} make deploy", True),
                (f"PGPASSWORD={S} make deploy X=1", False),
                (f"GH_TOKEN={S} git push origin main", False),
                ("echo " + "a " * 92 + f"; PASS={S} x", False),
            )
        ):
            lines += bash(command, "boom" if failed else "ok", failed, tid=f"t{n}")
        facts = digest.facts_from_lines(lines, "/h")
        shown = digest.build_digest(Segment("s"), facts, "", 9000, [], [])
        self.assertIn("$ PGPASSWORD=[masked] make deploy (error)", shown)
        self.assertIn("Learning moments", shown)
        self.assertIn("- GH_TOKEN=[masked] git push origin main", shown)
        self.assertNotIn(S[:3], shown)
        self.assertEqual(procrunio.short(f"mysql -p{S} db"), "mysql -p[masked] db")
        self.assertIn(S, facts.events[0].raw)  # what is compared stays as it was typed

    @timing
    def test_long_odd_input_stays_fast(self) -> None:
        for piece in ODD:
            for start in ("", '"'):
                text = (start + piece * SIZE)[:SIZE]
                started = time.perf_counter()
                mask(text)
                self.assertLess(time.perf_counter() - started, slack(3.0), start + piece)

    @timing
    def test_no_pattern_reads_long_odd_input_again_and_again(self) -> None:
        rules = [r for r in vars(maskforms).values() if isinstance(r, re.Pattern)]
        rules += [*maskforms.PLAIN, *(r for pair in maskforms.ARGUMENTS for r in pair)]
        self.assertGreater(len(rules), 40)
        for piece in ODD:
            text = (piece * SIZE)[:SIZE]
            for rule in rules:
                started = time.perf_counter()
                for _ in rule.finditer(text):
                    pass
                spent = time.perf_counter() - started
                self.assertLess(spent, slack(1.5), (piece, rule.pattern))


if __name__ == "__main__":
    unittest.main()
