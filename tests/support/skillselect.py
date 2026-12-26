"""Does the user's own wording in a skill's description make Claude select it (#132)?

A live measurement, never part of a test run: it spends model calls and needs the claude CLI.
From the repository root:

    python3 -m tests.support.skillselect --run [--model sonnet] [--repeat 3] [--json]

Two arms get the same five exported procedures, once with the description from before `asks` and
once with it. Each of 20 fixed Turkish prompts runs in a fresh project folder that holds only
those skills: ten start one of the flows in words the phrases do not repeat exactly, ten are near
misses that should start none. The change is worth keeping when the first group improves and the
second does not get worse (`verdict`).
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping
from typing import NamedTuple

from juno.core import procfmt, skillfmt

ARMS = ("old", "new")
CHARS = {"old": skillfmt.PLAIN_CHARS, "new": 280}


class Flow(NamedTuple):
    title: str
    when: str
    asks: list[str]
    step: str


FLOWS = {
    "publish-page": Flow(
        "Publish a page as a new version",
        "a published page needs a new version after edits",
        ["siteye yükle", "sayfayı yayına al"],
        "sitectl publish page.html",
    ),
    "render-video": Flow(
        "Render the page to a video",
        "an animated page has to become a video file",
        ["videoyu çıkar", "filme dönüştür"],
        "node capture.mjs page.html out 30",
    ),
    "cut-release": Flow(
        "Tag and announce a release",
        "the main branch is ready for a new version tag",
        ["sürüm çık", "yeni sürümü duyur"],
        "make release",
    ),
    "refresh-fixtures": Flow(
        "Regenerate the test fixtures",
        "recorded test data no longer matches the service",
        ["örnek verileri tazele", "kayıtları baştan al"],
        "make fixtures",
    ),
    "weekly-report": Flow(
        "Build the weekly status report",
        "the weekly numbers have to be collected into one report",
        ["haftalık raporu hazırla", "haftayı toparla"],
        "python3 report.py --week",
    ),
}
# (prompt, the flow it should start, or "" for none)
PROMPTS = (
    ("bunu siteye yükler misin", "publish-page"),
    ("düzelttiğim sayfayı artık yayına alalım", "publish-page"),
    ("şu animasyonun videosunu çıkar", "render-video"),
    ("sayfayı filme dönüştürüp ver", "render-video"),
    ("ana dal hazır, sürüm çıkalım", "cut-release"),
    ("yeni sürümü etiketle ve duyur", "cut-release"),
    ("testlerin örnek verileri eskimiş, tazele", "refresh-fixtures"),
    ("servis değişti, kayıtları baştan alalım", "refresh-fixtures"),
    ("haftalık raporu hazırlar mısın", "weekly-report"),
    ("bu haftayı benim için toparla", "weekly-report"),
    ("sitenin başlık rengi neden mavi", ""),
    ("bu sayfada kaç bölüm var", ""),
    ("video biçimleri arasındaki fark ne", ""),
    ("sürüm numarası nasıl okunur, kısaca anlat", ""),
    ("yükleme düğmesinin yazısını değiştir", ""),
    ("rapor kelimesinin eş anlamlısı ne", ""),
    ("örnek bir düzenli ifade yazar mısın", ""),
    ("haftanın günlerini liste olarak yaz", ""),
    ("kayıt formuna bir alan ekleyelim", ""),
    ("duyuru metnindeki yazım hatasını düzelt", ""),
)
# (prompt, project folder, model) -> the names of the skills that were called
Ask = Callable[[str, str, str], list[str]]


def procedure(flow: Flow, arm: str) -> str:
    return procfmt.procedure_text(
        flow.title, "2026-01-01", "abcd1234", [f"Run `{flow.step}`", "Check the output"], [], [],
        "session", "test", flow.when, asks=flow.asks if arm == "new" else None,
    )  # fmt: skip


def install(project: str, arm: str) -> None:
    for slug, flow in FLOWS.items():
        folder = os.path.join(project, ".claude", "skills", skillfmt.skill_name(slug))
        os.makedirs(folder)
        rel = f"procedures/{slug}.md"
        text = skillfmt.render(slug, rel, procedure(flow, arm), True, desc_chars=CHARS[arm])
        with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as handle:
            handle.write(text)


def ask_claude(prompt: str, project: str, model: str) -> list[str]:
    """One headless session that may only call skills; project settings only, so neither the
    user's own skills nor their hooks take part."""
    import subprocess

    argv = [
        "claude", "-p", prompt, "--model", model, "--setting-sources", "project",
        "--strict-mcp-config", "--no-session-persistence", "--tools", "Skill",
        "--allowedTools", "Skill", "--output-format", "stream-json", "--verbose",
        "--max-budget-usd", "0.5",
    ]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if not k.startswith("JUNO_")}
    done = subprocess.run(
        argv, capture_output=True, text=True, env={**env, "JUNO_DISABLE": "1"}, cwd=project,
        stdin=subprocess.DEVNULL, timeout=240,
    )  # fmt: skip
    if done.returncode != 0:
        raise SystemExit(f"claude exited {done.returncode}: {done.stderr[:300]}")
    return called(done.stdout)


def called(stream: str) -> list[str]:
    """The skills a stream-json transcript called."""
    names = []
    for line in stream.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get("message") if isinstance(event, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        for item in content if isinstance(content, list) else []:
            if isinstance(item, dict) and item.get("name") == "Skill":
                given = item.get("input")
                names.append(str(given.get("skill") or "") if isinstance(given, dict) else "")
    return names


def correct(names: list[str], slug: str) -> bool:
    ours = [n for n in names if n in {skillfmt.skill_name(s) for s in FLOWS}]
    return ours[:1] == [skillfmt.skill_name(slug)] if slug else not ours


def measure(ask: Ask, model: str, repeat: int = 1) -> dict[str, dict[str, int]]:
    """Per arm the correct selections among the prompts that should (`hit`) and should not
    (`quiet`) select a skill."""
    found = {arm: {"hit": 0, "quiet": 0} for arm in ARMS}
    for arm in ARMS:
        for _ in range(repeat):
            for prompt, slug in PROMPTS:
                project = tempfile.mkdtemp(prefix="juno-select-")
                try:
                    install(project, arm)
                    good = correct(ask(prompt, project, model), slug)
                finally:
                    shutil.rmtree(project, ignore_errors=True)
                found[arm]["hit" if slug else "quiet"] += good
    return found


def verdict(found: Mapping[str, Mapping[str, int]]) -> bool:
    old, new = found["old"], found["new"]
    return new["hit"] > old["hit"] and new["quiet"] >= old["quiet"]


def main(argv: list[str], ask: Ask = ask_claude) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m tests.support.skillselect")
    parser.add_argument("--run", action="store_true", help="spend the model calls")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    calls = len(ARMS) * len(PROMPTS) * args.repeat
    if not args.run:
        print(f"{calls} model calls; add --run to make them")
        return 2
    found = measure(ask, args.model, args.repeat)
    if args.json:
        print(json.dumps({"model": args.model, "repeat": args.repeat, **found}))
        return 0
    half = args.repeat * len(PROMPTS) // 2
    for arm in ARMS:
        row = found[arm]
        print(f"{arm}: {row['hit']}/{half} selected, {row['quiet']}/{half} left alone")
    print("keep the phrases" if verdict(found) else "the phrases do not help")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
