import copy
import os
import tomllib
from collections.abc import Mapping
from typing import Any

from juno import paths
from juno.core import fold, replylang, voicecues

LAUNCH_PATH = "~/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

DEFAULTS: dict[str, dict[str, Any]] = {
    "runtime": {"python": "", "plugin_root": ""},
    "paths": {"vault": paths.DEFAULT_VAULT, "state": "", "claude_dir": "~/.claude"},
    "language": {
        "preset": "multi",
        "reply": "auto",
        "correction_cues": [],
        "decision_cues": [],
        "user_cues": [],
        "self_cues": [],
        "stopwords": [],
    },
    "jira": {
        "base_url": "",
        "prefixes": [],
        "projects": [],
        "no_ticket_branches": ["develop", "master", "main", "HEAD"],
    },
    "privacy": {
        "allow_prefixes": [],
        "names": [],
    },
    "repos": {
        "roots": ["~/projects", "~/code", "~/src"],
        "overview_roots": [],
        "exclude": [],
        "ignore_paths": [],
    },
    "caps": {
        "hook_output_chars": 9500,
        "core_chars": 4000,
        "global_rules_chars": 5000,
        "pinned_rules_chars": 800,
        "global_rule_lines": 80,
        "scoped_rule_lines": 25,
        "overview_chars": 3000,
        "pack_chars": 4500,
        "max_full_packs": 4,
        "last_message_chars": 1500,
        "stub_excerpt_chars": 400,
        "quote_min_chars": 20,
        "run_max": 100,
        "rule_max_chars": 300,
        "overview_cards": 2,
        "pack_cards": 2,
        "pack_threads_chars": 500,
        "pack_knowledge_chars": 300,
        "subagent_chars": 3000,
        "subagent_global_rules_chars": 2500,
        "prefs_lines": 8,
        "prefs_chars": 1200,
    },
    "thresholds": {
        "meaningful_tool_calls": 15,
        "meaningful_user_turns": 5,
        "meaningful_signals": ["write", "rule", "staged", "cue"],
        "dirty_user_turns": 10,
        "dirty_tool_calls": 40,
        "reminder_spacing_turns": 3,
        "active_ticket_days": 14,
        "thread_stale_days": 30,
        "stale_days": 60,
        "profile_min_cards": 3,
        "stub_quiet_seconds": 1800,
        "stub_open_seconds": 86400,
        "hook_error_repeat": 3,
        "hook_error_window_hours": 24,
        "fire_warn_7d": 300,
        "silent_days": 3,
        "silent_sessions": 3,
        "refusal_warn_7d": 10,
    },
    "retention": {
        "ledger_days": 7,
        "backup_days": 30,
        "shadow_days": 365,
        "asks_days": 365,
        "usage_days": 365,
        "evidence_days": 365,
        "arm_segments_days": 365,
        "error_log_bytes": 1048576,
    },
    "shadow": {"enabled": True, "budget_ms": 150},
    "handoff": {
        "mode": "end",
        "model": "sonnet",
        "budget_usd": 0.3,
        "daily_budget_usd": 2.0,
        "min_run_usd": 0.05,
        "timeout_seconds": 240,
        "digest_chars": 16000,
        "ticket_chars": 6000,
        "extract": True,
        "precompact": "off",
        "claude_bin": "",
        "launch_path": LAUNCH_PATH,
    },
    "procedures": {
        "min_grounded": 2,
        "grounded_share": 0.5,
        "review_fails": 2,
        "retire_runs": 3,
        "stale_days": 30,
        "archive_days": 90,
        "review_days": 30,
        "max_active": 50,
        "led_archive_runs": 0,
    },
    "skills": {
        "export": True,
        "max_exported": 24,
        "description_chars": 280,
        "listing_chars": 2500,
        "model_invocation": "earned",
    },
    "recall": {"auto": True},
    "greeting": {"show": True},
    "glossary": {"learn": True},
    "judge": {"enabled": True, "mute": False},
    "evidence": {"store": True, "suffix": False},
    "threads": {
        "scan": True,
        "stale_days": 14,
        "keep_days": 30,
        "gh": "gh",
        "gh_owner": "",
        "gh_calls": 6,
        "gh_timeout_seconds": 10,
    },
    "triggers": {"stoplist": [], "warn_share": 0.1, "refuse_share": 0.3, "min_prompts": 20},
    "guards": {
        "min_failed": 5,
        "max_succeeded_share": 0.02,
        "replay_days": 30,
        "replay_seconds": 60,
    },
    "links": {"linked_block": False},
    "packs": {"purpose": False, "ranked_trim": False},
    "decay": {"window_days": 90},
    "keys": {"weight": 0.0, "model": ""},
    "self": {
        "max_lines": 12,
        "max_chars": 1200,
        "stretch_lines": 24,
        "stretch_chars": 2400,
        "inject": False,
    },
    "autonomy": {
        "auto": True,
        "kinds": [
            "triggers",
            "import",
            "threads",
            "staged",
            "prefs",
            "promote",
            "backfill",
            "procedures",
            "overflow",
        ],
        "overflow_apply": False,
        "promote_days": 7,
        "promote_days_global": 14,
    },
    "stale": {
        "auto_fix": False,
        "weekday": "sun",
        "start_hour": 9,
        "end_hour": 21,
        "model": "sonnet",
        "file_budget_usd": 0.4,
        "run_budget_usd": 3.0,
        "timeout_seconds": 600,
        "max_files": 10,
        "max_changes_per_file": 5,
        "max_changes_per_run": 25,
        "max_lines_per_file": 12,
        "branch_order": ["develop", "main", "master"],
        "fetch": True,
        "busy_minutes": 20,
    },
    "iris": {
        "learn": "off",
        "verify_cmd": ["iris", "verify"],
        "verify_timeout_seconds": 10,
        "max_changes_per_run": 20,
    },
    "voice": {
        "enabled": True,
        "outward_tools": [
            "mcp__*__*send*message*",
            "mcp__*__*post*message*",
            "mcp__*__*add*comment*",
            "mcp__*__*create*comment*",
            "mcp__*__*reply*",
            "mcp__*__*send*mail*",
            "mcp__*__*send*email*",
            "Bash(*gh pr comment*)",
            "Bash(*gh pr review*--body*)",
            "Bash(*gh pr review*-b *)",
            "Bash(*gh issue comment*)",
            "Bash(*gh issue create*)",
            "Bash(*gh pr create*)",
            "mcp__*__*create*issue*",
            "mcp__*__*update*issue*",
            "mcp__*__*edit*issue*",
            "mcp__*__*create*ticket*",
            "mcp__*__*update*ticket*",
            "mcp__*__*update*description*",
        ],
        "formal_targets": [
            "Bash(*gh issue create*)",
            "Bash(*gh pr create*)",
            "Bash(*gh issue comment*)",
            "mcp__*__*create*issue*",
            "mcp__*__*update*issue*",
            "mcp__*__*edit*issue*",
            "mcp__*__*create*ticket*",
            "mcp__*__*update*ticket*",
            "mcp__*__*update*description*",
            "mcp__*__*add*comment*",
            "mcp__*__*create*comment*",
        ],
        "draft_cues": [],
        "formal_cues": [],
        "voice_cues": [],
        "critique_cues": [],
        "min_samples": 15,
        "budget_chars": 2400,
        "import_max": 300,
        "import_max_age_days": 365,
    },
}

PRESETS: dict[str, dict[str, list[str]]] = {
    "none": {
        "correction_cues": [
            "don't",
            "do not",
            "always",
            "never",
            "stop doing",
            "prefer",
            "from now on",
        ],
        "decision_cues": [
            "from now on",
            "we decided",
            "we agreed",
            "let's go with",
            "remember that",
            "going forward",
            "the decision is",
        ],
        "user_cues": ["wrong", "again", "still", "not what", "don't", "stop", "instead"],
        "self_cues": [
            "you're right",
            "i was wrong",
            "my mistake",
            "actually",
            "turns out",
            "root cause",
            "the real cause",
        ],
        "stopwords": (
            "the and for with that this from have should always never dont don't please make sure"
            " when what there their they them then than into also just only more some your about"
            " will would could does doing done here where which while each every must like want"
            " need used using these those been being were"
        ).split(),
    },
    "tr": {
        "correction_cues": [
            "hayır",
            "yanlış",
            "bundan sonra",
            "her zaman",
            "asla",
            "istemiyorum",
            "olmasın",
            "kullanma",
            "yapma",
            "don't",
            "do not",
            "always",
            "never",
            "stop doing",
            "prefer",
        ],
        "decision_cues": [
            "bundan sonra",
            "karar verdik",
            "anlastik",
            "su sekilde yapalim",
            "unutma ki",
            "bundan boyle",
            "from now on",
            "we decided",
            "let's go with",
            "remember that",
        ],
        "user_cues": [
            "hayir",
            "yanlis",
            "degil",
            "olmadi",
            "olmuyor",
            "hala",
            "yine",
            "tekrar",
            "neden",
            "niye",
            "dur",
            "boyle degil",
            "hatali",
            "wrong",
            "again",
            "still",
            "not what",
            "don't",
            "stop",
            "instead",
        ],
        "self_cues": [
            "haklisin",
            "yanilmisim",
            "hatam",
            "yanlis yaptim",
            "aslinda",
            "meger",
            "asil sebep",
            "kok neden",
            "you're right",
            "i was wrong",
            "my mistake",
            "actually",
            "turns out",
            "root cause",
            "the real cause",
        ],
        "stopwords": (
            "bu su o bir ve ile icin olan olsun gibi daha veya degil lutfen simdi sonra bundan"
            " artik bunu sunu bana beni sana onlar kadar diye yani hicbir hep her zaman asla sey"
            " seyi"
            " sadece ama fakat the and for with that this from have should always never dont don't"
            " please make sure when what there their they them then than into also just only more"
            " some your about will would could does doing done here where which while each every"
            " must like want need used using these those been being were"
        ).split(),
    },
}

LANGUAGE_LISTS = ("correction_cues", "decision_cues", "user_cues", "self_cues", "stopwords")


def type_ok(default: Any, value: Any) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(default, str):
        return isinstance(value, str)
    if isinstance(default, list):
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    return False


def union_preset(presets: dict[str, dict[str, list[str]]]) -> dict[str, list[str]]:
    """Every list of every preset, in preset order, without repeats: the `multi` preset."""
    out: dict[str, list[str]] = {}
    for table in presets.values():
        for key, words in table.items():
            merged = out.setdefault(key, [])
            merged += [w for w in words if w not in merged]
    return out


PRESETS["multi"] = union_preset(PRESETS)
fold.register_turkish_only(
    w for key, words in PRESETS["tr"].items() for w in words if w not in PRESETS["none"][key]
)


class Config:
    def __init__(
        self,
        values: dict[str, dict[str, Any]],
        warnings: list[str],
        explicit: set[tuple[str, str]],
        path: str,
        env: Mapping[str, str],
    ) -> None:
        self.values = values
        self.warnings = warnings
        self.explicit = explicit
        self.path = path
        self.env = env

    def get(self, section: str, key: str) -> Any:
        return self.values[section][key]

    def get_str(self, section: str, key: str) -> str:
        value = self.values[section][key]
        assert isinstance(value, str)
        return value

    def get_int(self, section: str, key: str) -> int:
        value = self.values[section][key]
        assert isinstance(value, int)
        return value

    def get_float(self, section: str, key: str) -> float:
        value = self.values[section][key]
        assert isinstance(value, (int, float))
        return float(value)

    def get_bool(self, section: str, key: str) -> bool:
        value = self.values[section][key]
        assert isinstance(value, bool)
        return value

    def get_list(self, section: str, key: str) -> list[str]:
        value = self.values[section][key]
        assert isinstance(value, list)
        return [str(item) for item in value]

    def privacy_prefixes(self) -> list[str]:
        """[jira] prefixes plus [privacy] allow_prefixes, for the privacy scan only.

        Without jira prefixes the scan already exempts every WORD-digits key except the personal
        prefixes (TC, ID, SSN, ...), so allow_prefixes still counts then: `TC-123456` test case
        keys are allowed only by naming TC."""
        return [*self.get_list("jira", "prefixes"), *self.get_list("privacy", "allow_prefixes")]

    def language_list(self, key: str) -> list[str]:
        if ("language", key) in self.explicit:
            return self.get_list("language", key)
        return list(PRESETS[self.get_str("language", "preset")][key])

    def reply_language(self) -> str:
        """The language replies are checked for by the Stop hook ('' when none)."""
        return replylang.expected(
            self.get_str("language", "reply"), self.get_str("language", "preset")
        )

    def voice_list(self, key: str) -> list[str]:
        if ("voice", key) in self.explicit:
            return self.get_list("voice", key)
        return list(voicecues.PRESETS[self.get_str("language", "preset")][key])

    @property
    def vault(self) -> str:
        return paths.vault_dir(self.env, self.get_str("paths", "vault"))

    @property
    def state(self) -> str:
        return paths.state_dir(self.env, self.get_str("paths", "state"))

    @property
    def claude_dir(self) -> str:
        return paths.claude_dir(self.env, self.get_str("paths", "claude_dir"))

    def configured_roots(self) -> list[str]:
        override = self.env.get("JUNO_REPO_ROOTS", "")
        raw = override.split(os.pathsep) if override else self.get_list("repos", "roots")
        return [paths.expand(item, self.env) for item in raw if item]

    def repo_roots(self) -> list[str]:
        return [root for root in self.configured_roots() if os.path.isdir(root)]

    def overview_roots(self) -> list[str]:
        configured = [
            paths.expand(item, self.env) for item in self.get_list("repos", "overview_roots")
        ]
        if configured:
            return configured
        roots = self.repo_roots()
        return roots[:1]


RANGES: dict[tuple[str, str], tuple[int, int]] = {
    ("skills", "max_exported"): (1, 50),
    ("skills", "description_chars"): (60, 500),
    ("skills", "listing_chars"): (0, 20000),
}


def clamp(values: dict[str, dict[str, Any]], warnings: list[str]) -> None:
    for (section, key), (low, high) in RANGES.items():
        value = values[section][key]
        if not low <= value <= high:
            values[section][key] = min(max(value, low), high)
            warnings.append(
                f"config: {section}.{key} {value} is out of range {low}-{high}; "
                f"{values[section][key]} used"
            )


def merge_values(
    data: Mapping[str, Any], warnings: list[str]
) -> tuple[dict[str, dict[str, Any]], set[tuple[str, str]]]:
    values = copy.deepcopy(DEFAULTS)
    explicit: set[tuple[str, str]] = set()
    for section, defaults in DEFAULTS.items():
        given = data.get(section)
        if given is None:
            continue
        if not isinstance(given, dict):
            warnings.append(f"config: [{section}] is not a table; defaults used")
            continue
        for key, default in defaults.items():
            if key not in given:
                continue
            if type_ok(default, given[key]):
                values[section][key] = given[key]
                explicit.add((section, key))
            else:
                warnings.append(f"config: {section}.{key} has the wrong type; default used")
    if values["language"]["preset"] not in PRESETS:
        warnings.append("config: language.preset is unknown; 'multi' used")
        values["language"]["preset"] = "multi"
    if values["language"]["reply"] not in replylang.SETTINGS:
        warnings.append("config: language.reply is unknown; 'auto' used")
        values["language"]["reply"] = "auto"
    clamp(values, warnings)
    return values, explicit


def load(env: Mapping[str, str] | None = None, path: str | None = None) -> Config:
    env = os.environ if env is None else env
    path = path or paths.config_path(env)
    warnings: list[str] = []
    data: Mapping[str, Any] = {}
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        pass
    except (OSError, tomllib.TOMLDecodeError) as error:
        warnings.append(f"config: cannot read {path} ({error}); defaults used")
    values, explicit = merge_values(data, warnings)
    return Config(values, warnings, explicit, path, env)
