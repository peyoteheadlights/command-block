"""Make the key that signs releases, once (docs/releases.md).

The easy way, on Windows: double-click ``make-update-key.cmd`` in the
project folder. It runs this with ``--github``, which:

1. checks the GitHub CLI (``gh``) is installed and signed in;
2. makes the key pair;
3. saves the private half as the repository's Actions secret
   MCSC_UPDATE_SIGNING_KEY (``gh secret set``, through stdin: it is never
   on the command line or in a file);
4. writes the public half into agent/signing.py (UPDATE_PUBLIC_KEY), which
   you commit: every copy built from then on checks updates with it.

It never writes the private key to a file. It offers to show it once, so
you can keep a copy in a password manager.

Without ``--github`` it only prints the private key, for you to paste into
GitHub (Settings > Secrets and variables > Actions) yourself.

If a key already exists (in agent/signing.py or on GitHub), it asks before
making a new one: copies built with the old public key then refuse updates
until the new version is installed by hand once.

``--requirements`` prints the hashed lines from requirements.lock for the
only libraries this needs (cryptography and what it uses), so the batch file
installs just those. The whole lock has libraries with no ready-made build
for a Python newer than the app supports yet, and pip can't build them on a
PC without a compiler.

``--data`` makes the data key the same way (``make-data-key.cmd``): it signs
the safety notes file (data/catalog.json, .github/workflows/notes.yml). Its
private half goes to the secret MCSC_DATA_SIGNING_KEY, its public half into
agent/notes.py (DATA_PUBLIC_KEY).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SIGNING = ROOT / "agent" / "signing.py"
NOTES = ROOT / "agent" / "notes.py"
DOWNLOADS = ROOT / "agent" / "downloads.py"
LOCK = ROOT / "requirements.lock"
# What ``from agent import signing`` needs, by name in requirements.lock.
NEEDS = ("cryptography", "cffi", "pycparser")
GITHUB_NAME = "MCSC_UPDATE_SIGNING_KEY"  # what the release workflow reads it as
BATCH = "make-update-key.cmd"
CONFIRM = "REPLACE"


@dataclass(frozen=True)
class Key:
    file: Path  # where the public half goes
    name: str  # the line in that file
    github_name: str  # the GitHub secret the private half goes to
    batch: str
    refused: str  # what copies with the old key refuse

    def line(self) -> re.Pattern[str]:
        return re.compile(rf'^{self.name} = "(.*)"$', re.MULTILINE)


UPDATE = Key(
    SIGNING,
    "UPDATE_PUBLIC_KEY",
    GITHUB_NAME,
    BATCH,
    "updates until the new version is installed by hand once",
)
DATA = Key(
    NOTES,
    "DATA_PUBLIC_KEY",
    "MCSC_DATA_SIGNING_KEY",
    "make-data-key.cmd",
    "new safety notes until they update to a version with the new key",
)

Run = Callable[..., subprocess.CompletedProcess]


def write_public_key(public: str, path: Path = SIGNING, key: Key = UPDATE) -> None:
    text = path.read_text(encoding="utf-8")
    if not key.line().search(text):
        raise SystemExit(f"{path} has no {key.name} line")
    path.write_text(key.line().sub(f'{key.name} = "{public}"', text, count=1), encoding="utf-8")


def built_in_key(path: Path = SIGNING, key: Key = UPDATE) -> str:
    match = key.line().search(path.read_text(encoding="utf-8"))
    return match.group(1).strip() if match else ""


def run_gh(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gh", *args], input=stdin, capture_output=True, text=True, check=False, timeout=60
    )


def github_problem(
    repo: str, run: Run, which: Callable[[str], str | None], batch: str = BATCH
) -> str | None:
    """Why gh can't save the secret yet, in words the maintainer can act on."""
    if which("gh") is None:
        return (
            "The GitHub CLI (gh) isn't installed.\n"
            "Install it from https://cli.github.com (or in PowerShell: "
            "winget install --id GitHub.cli),\n"
            f"then close this window and double-click {batch} again."
        )
    if run(["auth", "status", "--hostname", "github.com"]).returncode != 0:
        return (
            "gh isn't signed in to GitHub.\n"
            "In PowerShell run:  gh auth login\n"
            f"then double-click {batch} again."
        )
    listed = run(["secret", "list", "--repo", repo])
    if listed.returncode != 0:
        detail = (listed.stderr or listed.stdout).strip()
        return (
            f"gh can't reach the secrets of {repo}:\n    {detail}\n"
            "Sign in with the account that owns the repository (gh auth login), then try again."
        )
    return None


def secret_exists(repo: str, run: Run, name: str = GITHUB_NAME) -> bool:
    listed = run(["secret", "list", "--repo", repo])
    return any(line.split("\t")[0].strip() == name for line in listed.stdout.splitlines())


def to_github(
    repo: str,
    *,
    signing_file: Path = SIGNING,
    key: Key = UPDATE,
    run: Run = run_gh,
    which: Callable[[str], str | None] = shutil.which,
    ask: Callable[[str], str] = input,
) -> int:
    from agent import signing

    shown = f"agent/{signing_file.name}"
    if not key.line().search(signing_file.read_text(encoding="utf-8")):
        print(f"{signing_file} has no {key.name} line. Nothing was changed.")
        return 1
    problem = github_problem(repo, run, which, key.batch)
    if problem:
        print(problem)
        print("\nNothing was changed.")
        return 1

    existing = []
    if built_in_key(signing_file, key):
        existing.append(f"{shown} already has a public key.")
    if secret_exists(repo, run, key.github_name):
        existing.append(f"GitHub already has the secret {key.github_name}.")
    if existing:
        print("\n".join(existing))
        print(
            "Making a new key replaces it. Copies already installed with the old key\n"
            f"will refuse {key.refused}.\n"
            "Only do this if the old private key was lost or leaked."
        )
        if ask(f"Type {CONFIRM} to make a new key, or press Enter to stop: ").strip() != CONFIRM:
            print("Stopped. Nothing was changed.")
            return 1

    private, public = signing.new_key()
    saved = run(["secret", "set", key.github_name, "--repo", repo], stdin=private)
    if saved.returncode != 0:
        detail = (saved.stderr or saved.stdout).strip()
        print(f"GitHub didn't take the secret:\n    {detail}\nNothing was changed.")
        return 1
    write_public_key(public, signing_file, key)

    print(f"\nDone. The private key is saved on GitHub as the secret {key.github_name}")
    print(f"for {repo}. It isn't in any file on this PC.")
    print(f"The public key was written to {shown}.\n")
    answer = ask("Show the private key once, to keep a copy in your password manager? [y/N] ")
    if answer.strip().lower() in ("y", "yes"):
        print(f"\n    {private}\n")
        print("Save it now, then close this window. It isn't shown again.")
    else:
        print("Not shown. If the GitHub secret is ever lost, run this again to make a new key.")
    print("\nLast step: commit the public key. In PowerShell, in the project folder:")
    print(f"    git add {shown}")
    print('    git commit -m "Add the new signing public key"')
    print("    git push origin HEAD")
    return 0


def print_only(key: Key = UPDATE) -> int:
    from agent import signing

    if built_in_key(key.file, key) and "--replace" not in sys.argv:
        print(f"A key is already built in ({key.file.relative_to(ROOT)}).")
        print("Run this with --replace only if the private key was lost or leaked.")
        return 1
    private, public = signing.new_key()
    write_public_key(public, key.file, key)
    print("Private key (save it now; it isn't shown again or written anywhere):\n")
    print(f"    {private}\n")
    print("1. GitHub > Settings > Secrets and variables > Actions > New repository secret")
    print(f"   Name: {key.github_name}   Value: the line above")
    print("2. Save the same line in your password manager.")
    print(f"\nThe public key was written to {key.file.relative_to(ROOT)}. Commit that change.")
    return 0


def repository(path: Path = DOWNLOADS) -> str:
    """The repository updates come from, read from agent/downloads.py's text:
    importing it would need its web libraries, which this doesn't install."""
    match = re.search(r'^REPO = "([^"]+)"$', path.read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        raise SystemExit(f"{path} has no REPO line")
    return match.group(1)


def needed_requirements(lock: Path = LOCK, names: tuple[str, ...] = NEEDS) -> str:
    """The pinned, hashed entries for ``names`` from the lock, as a requirements file."""
    picked: list[str] = []
    keep = False
    for line in lock.read_text(encoding="utf-8").splitlines():
        if line and not line[0].isspace():
            keep = re.split(r"[=<>!~ ;\\[]", line, maxsplit=1)[0].lower() in names
        if keep and not line.lstrip().startswith("#"):
            picked.append(line)
    return "\n".join(picked) + "\n"


def main() -> int:
    if "--requirements" in sys.argv:
        sys.stdout.write(needed_requirements())
        return 0
    key = DATA if "--data" in sys.argv else UPDATE
    if "--github" in sys.argv:
        return to_github(repository(), signing_file=key.file, key=key)
    return print_only(key)


if __name__ == "__main__":
    raise SystemExit(main())
