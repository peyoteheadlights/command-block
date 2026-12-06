"""Sign the safety notes file (run by .github/workflows/notes.yml).

    MCSC_DATA_SIGNING_KEY=... python scripts/sign_notes.py data/catalog.json

It writes catalog.json.sig next to the file. It refuses when the secret is
missing, when its public half isn't a data key built into the app
(agent/notes.py), or when the app itself would refuse the file.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def sign_notes(path: Path, private_key: str) -> Path:
    from agent import __version__, notes, signing

    keys = [notes.DATA_PUBLIC_KEY, notes.DATA_NEXT_KEY]
    if signing.public_key_of(private_key) not in keys:
        raise SystemExit(
            "::error::MCSC_DATA_SIGNING_KEY isn't the key built into agent/notes.py, "
            "so it wasn't used. Commit the agent/notes.py change make-data-key.cmd "
            "made, or run make-data-key.cmd again (docs/releases.md)."
        )
    document = path.read_bytes()
    signature = signing.sign(document, private_key)
    try:
        notes.check(document, signature, keys, 0, time.time(), __version__)
    except notes.NotesRefused as exc:
        raise SystemExit(f"::error::The app would refuse {path.name}: {exc}") from exc
    sig = path.with_name(path.name + ".sig")
    sig.write_text(signature, encoding="utf-8")
    return sig


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__)
        return 2
    key = os.environ.get("MCSC_DATA_SIGNING_KEY", "").strip()
    if not key:
        print(
            "::error::The GitHub secret MCSC_DATA_SIGNING_KEY isn't set. On your PC, "
            "double-click make-data-key.cmd in the project folder (docs/releases.md)."
        )
        return 1
    sig = sign_notes(Path(args[0]), key)
    print(f"signed: {sig.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
