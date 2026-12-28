"""Checks the words in the repo against docs/style.md.

    python scripts/check_style.py

What people read (the shared words, the feed, and every .md file) must follow
the rules, so a hit there fails. In code it only prints a warning, because
most of what it finds there is a comment. It can't judge a word that is right
in one sentence and wrong in another, such as "client": that takes a reader.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READ_BY_PEOPLE = (".md", "shared/strings.json", "shared/feed.json")
CODE = (".py", ".kt", ".swift", ".java", ".toml", ".yml", ".ps1", ".cmd", ".ts")
RULES = {
    "an em dash": "\u2014",
    "an emoji": "[\U0001f300-\U0001faff\u2600-\u26ff\u2705\u2728\u274c\u2b50]",
    "a planning name": r"\bPhase \d",
    "a private path": "/mnt/project-files",
}
# Only a warning everywhere: these can also be right.
MAYBE = {
    "text about a task, not the code": r"\bthe handoff\b|\bticket \d|\bMark(?:'s (?:pick|rule)|,)",
}


def never_say() -> str:
    """The words under "Never" in docs/style.md, as one pattern."""
    page = (ROOT / "docs" / "style.md").read_text(encoding="utf-8")
    words = re.search(r"^Never: (.+?)\.$", page, re.M | re.S)
    assert words, 'docs/style.md needs its "Never: ..." list'
    return r"\b(?:" + "|".join(re.escape(w) for w in re.split(r",\s+", words[1])) + r")\b"


def hits(text: str, rules: dict[str, str]) -> Iterator[tuple[int, str]]:
    for number, line in enumerate(text.splitlines(), 1):
        for name, pattern in rules.items():
            if re.search(pattern, line):
                yield number, name


def main() -> int:
    rules = {**RULES, "a word docs/style.md says to avoid": f"(?i:{never_say()})"}
    skip = {"docs/style.md", "scripts/check_style.py"}
    names = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    failed = 0
    for name in names:
        if name in skip or name.startswith("tests/") or not name.endswith(READ_BY_PEOPLE + CODE):
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        strict = name.endswith(READ_BY_PEOPLE)
        found = [(strict, *hit) for hit in hits(text, rules)]
        found += [(False, *hit) for hit in hits(text, MAYBE)]
        for fails, line, what in found:
            failed += fails
            kind = "error" if fails else "warning"
            if os.environ.get("GITHUB_ACTIONS"):
                print(f"::{kind} file={name},line={line}::{what}")
            else:
                print(f"{kind}: {name}:{line}: {what}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
