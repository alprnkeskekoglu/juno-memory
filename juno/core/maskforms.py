"""The forms in which a shell command holds a secret: patterns only, `commandmask` applies them.

Every pattern ends where the value starts."""

import re

SECRET_NAME = (
    r"(?:pass|secret|token|api[_.-]?key|access[_.-]?key|private[_.-]?key|credential"
    r"|auth(?!or(?!iz))|[s\u015f]ifre|parola|(?<![^\W_])(?:pwd?|tok)(?![^\W_])"
    r"|(?<![^\W_])jwt(?![^\W_])|(?<![^\W_])(?:key|pin|bearer)(?=[+=]))"
)
FLAG_NAME = (
    r"(?:pass|passwd|password|passphrase|pwd|pw|token|secret|api[-_]?key|access[-_]?key"
    r"|private[-_]?key|secret[-_]?key|credentials?|auth|bearer|[s\u015f]ifre|parola)"
)
ASSIGN_RE = re.compile(rf"(?i)(?<![\w.-])-?(?!-)[\w.]{{0,60}}?{SECRET_NAME}[\w.]{{0,60}}\+?=")
FLAG_RE = re.compile(
    rf"(?i)(?<![\w-])--(?!no-)(?:[a-z0-9]+[-_.]){{0,6}}{FLAG_NAME}"
    r"(?:[-_.](?:key|token|value|string|header|password))*(?:=|[ \t]+(?!-))"
)
JSON_RE = re.compile(rf"(?i)\\?[\"'][\w.-]{{0,60}}?{SECRET_NAME}[\w.-]{{0,60}}\\?[\"']\s*:\s*")
JSON_VALUE_RE = re.compile(
    r"\\\"(?:(?!\\\").)*(?:\\\")?|\"(?:[^\"\\]|\\.)*\"?|'[^']*'?|\[[^\]]*\]?|[^\s,}\]\"']+",
    re.DOTALL,
)
HEADER_RE = re.compile(
    r"(?i)(?<![\w-])(?:(?:set-)?cookie|(?:proxy-)?authorization|api-?key|private-token"
    r"|x-[\w-]{0,40}?(?:key|token|secret|auth|password|session)[\w-]{0,40})[ \t]*:[ \t]*"
)
SCHEME_RE = re.compile(r"(?i)(?:bearer|basic|token|digest)\s+")

# `password: x` in a file that is written, `login x password y`, a value beside a variable's name
PLAIN = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(?<![\w-])(?:\w{1,40}_)?(?:password|passwd|secret|parola|[s\u015f]ifre):\s*(?=[^\s:])",
        r"\blogin\s+\S{1,80}\s+password\s+(?=\S)",
        r"\bset(?:env)?\s+(?!password\s+(?:for\b|=))(?:-\w+\s+)*"
        rf"(?=\w{{0,60}}?{SECRET_NAME})\w{{1,80}}[ \t]+(?=\S)",
        rf"\$\{{?(?=\w{{0,60}}?{SECRET_NAME})\w{{1,80}}\}}?\"?\s*(?:[!=]=|=~?)\s*(?=\S)",
        r"(?<=[?&])(?:x-\w{1,8}-)?(?:sig|signature)=(?=\S)",
        r"\bauth\s*=\s*\(\s*(?:'[^'\n]{0,80}'|\"[^\"\n]{0,80}\")\s*,\s*(?=[\"'])",
    )
)
# A quoted value in SQL, where the words before it say that it is a password
SQL_RE = re.compile(
    r"\b(?:(?:alter|create)\s+(?:user|role|login)\b[^;\n]{0,200}?\bpassword"
    r"|identified\s+(?:with\s+\S{1,60}\s+)?by|set\s+password\b[^;\n]{0,80}?=)"
    r"\s*(?:=\s*|\(\s*)?(?:(?:old_)?password\s*\(\s*)?(?=\\?[\"'])",
    re.IGNORECASE,
)
# (a program, the option or the argument its password follows)
ARGUMENTS = tuple(
    (re.compile(program), re.compile(option))
    for program, option in (
        (r"\b(?:mysql\w*|mariadb[\w-]*)(?=\s)", r"(?<=[\s\"'])-p(?=\S)"),
        (r"\bsshpass(?=\s)", r"(?<=[\s\"'])-p\s*(?=\S)"),
        (r"\bmongo(?:sh|dump|restore|export|import)?(?=\s)", r"(?<=[\s\"'])-p\s*(?=[^\s-])"),
        (r"\b(?:docker|podman|nerdctl|buildah|skopeo|oras|oc|az|helm\s+registry)\s+login(?=\s)",
         r"(?<=[\s\"'])-p\s*(?=\S)"),
        (r"\btwine\s+upload(?=\s)", r"(?<=\s)-p\s*(?=\S)"),
        (r"\b(?:keytool|jarsigner)(?=\s)", r"(?<=\s)-\w{0,12}pass\s+(?=\S)"),
        (r"\bsecurity\s+add-\w{1,20}-password(?=\s)", r"(?<=\s)-w\s+(?=[^\s-])"),
        (r"\bsecurity\s+(?:import|\w{1,20}-keychain(?:-password)?)(?=\s)",
         r"(?<=\s)-[opP]\s+(?=[^\s-])"),
        (r"\b(?:sqlcmd|osql|bcp)(?=\s)", r"(?<=\s)-P\s*(?=\S)"),
        (r"\b(?:sqlplus|sqlldr|expdp|impdp)(?=\s)",
         r"(?<=[\s\"'])[\w.$]{1,60}/(?=[^\s/@])"),
        (r"\blftp(?=\s)", r"(?<=\s)-u\s*[\"']?[^\s,\"']{1,80},(?=\S)"),
        (r"\bsmbclient(?=\s)", r"(?<=\s)//\S{1,200}\s+(?=[^\s-])"),
        (r"\bnet\s+use(?=\s)", r"\\\\\S{1,200}\s+(?=[^\s/-])"),
        (r"\bssh-keygen(?=\s)", r"(?<=\s)-[NP]\s*(?!''|\"\")(?=\S)"),
        (r"\bnmcli(?=\s)", r"(?<=\s)(?:password|\S{0,60}\.psk)\s+(?=\S)"),
        (r"\bwpa_passphrase(?=\s)",
         r"(?<=wpa_passphrase)\s+(?:'[^']*'|\"[^\"]*\"|\S{1,80})\s+(?=\S)"),
        (r"\brabbitmqctl\b[^;|&\n]{0,80}?\s(?:add_user|change_password)(?=\s)",
         r"(?<=user|word)\s+\S{1,80}\s+(?=\S)"),
        (r"\b(?:pscp|plink|psftp)(?=\s)", r"(?<=\s)-pw\s+(?=\S)"),
        (r"\bmc\s+alias\s+set(?=\s)", r"(?<=set)(?:\s+\S{1,200}){3}\s+(?=[^\s-])"),
        (r"\bosascript(?=\s)", r"\bpassword\s+(?=\\?\")"),
        (r"\b(?:https?|xh)(?=\s)", r"(?<=\s)-a\s*[\"']?[^\s:\"']{1,80}:(?=\S)"),
        (r"\bvault\s+kv\s+(?:put|patch)(?=\s)", r"(?<=\s)[\w.-]{1,80}=(?=\S)"),
        (r"\bredis-cli(?=\s)", r"(?<=\s)-a\s+(?=\S)"),
        (r"\b(?:zip|unzip)(?=\s)", r"(?<=\s)-P\s*(?=\S)"),
        (r"\b(?:7z\w*|unrar|rar)(?=\s)", r"(?<=\s)-(?:p|hp)(?=\S)"),
        (r"\bldap\w+(?=\s)", r"(?<=\s)-w\s*(?=\S)"),
        (r"\bopenssl(?=\s)", r"(?<=\s)-[kK]\s+(?=\S)|(?<=[\s\"'])pass:(?=\S)"),
        (r"\bsmbclient(?=\s)", r"(?<=\s)-U\s*[\"']?[^\s%\"']{1,80}%(?=\S)"),
        (r"\bhtpasswd(?=\s)",
         r"(?<=\s)-\w{0,8}b\w{0,8}\s+(?:-\w+\s+)*\S{1,200}\s+\S{1,80}\s+(?=\S)"),
        (r"\bvault\s+login(?=\s)", r"(?<=login)\s+(?!-)(?:token=)?(?=\S)"),
        (r"\bgh\s+(?:secret|variable)\s+set(?=\s)", r"(?<=\s)(?:-b|--body)(?:\s+|=|(?=\S))(?=\S)"),
        (r"\b(?:aws|npm|yarn|pnpm|git|gcloud|rclone|pip3?)(?=\s)[^;|&\n]{0,80}?\s(?:set|config)(?=\s)",
         rf"(?i)(?<=\s)(?!-)(?=[^\s=]{{0,80}}?(?:{SECRET_NAME}|_key))[^\s=]{{1,120}}\s+(?=[^\s-])"),
        (r"\bkubectl\b[^;|&\n]{0,80}?\bsecret(?=\s)",
         r"--from-literal[\s=]+[\"']?[^\s=\"']{1,80}="),
        (r"\b\w+\s+(?:secrets?\s+(?:set|put|import)|config:set)(?=\s)",
         r"(?<=[\s\"'])[A-Za-z_]\w{0,80}=(?=\S)"),
    )
)  # fmt: skip
CURL_RE = re.compile(r"\bcurl(?=\s)")
CURL_USER_RE = re.compile(r"(?<=\s)(?:-[A-Za-z]*[uU]\s*|--(?:proxy-)?user(?:\s+|=))(?=\S)")
CURL_COOKIE_RE = re.compile(r"(?<=\s)(?:-[A-Za-z]*b\s*|--cookie(?:\s+|=))(?=\S)")
# What is printed into a command that reads its password from there
PRINT_RE = re.compile(r"\b(?:echo|printf)(?:[ \t]+-[neE]+(?=\s))*[ \t]+(?=\S)")
HERE_RE = re.compile(r"(?<!<)<<<(?!<)\s*(?=\S)")
READS_RE = re.compile(
    rf"(?i)--(?:password|token|secret|passphrase)-stdin\b|--with-token\b|\bsudo\s[^|;\n]{{0,80}}?"
    r"(?<=\s)-(?-i:\w{0,8}S)|\bpasswd\b[^|;\n]{0,80}--stdin|\bchpasswd\b|\bkinit\b|\bcryptsetup\b"
    r"|\bgh\s+secret\s+set\b|\bsecrets?\s+(?:put|set|create)\b|\bvault\s+login\b|--passphrase-fd\b"
    rf"|\bread\s[^|;\n]{{0,80}}?\w{{0,40}}?{SECRET_NAME}"
)
SHELL_CODE_RE = re.compile(r"(?:\s-\w*c|\beval|\bssh\s[^|;&]*)\s*$")
KEPT_RE = re.compile(r"\$\w+|\$\{\w+\}|\[masked\]|\[redacted:[\w=-]+\]")
