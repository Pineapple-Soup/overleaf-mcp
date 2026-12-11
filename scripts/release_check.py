"""Pre-release consistency check, and release notes from the changelog.

    uv run python scripts/release_check.py v0.2.0 [--notes-out notes.md]

Fails unless the tag, pyproject.toml, manifest.json and a dated CHANGELOG.md section
all agree on the version. With --notes-out, writes that changelog section to a file
for use as the GitHub release notes.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def changelog_section(version: str) -> str | None:
    text = (ROOT / "CHANGELOG.md").read_text()
    m = re.search(rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}\n(.*?)(?=^## \[|\Z)",
                  text, re.S | re.M)
    return m.group(1).strip() if m else None


def main(argv: list[str]) -> int:
    if not argv or not re.fullmatch(r"v\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?", argv[0]):
        print(__doc__)
        return 2
    version = argv[0][1:]
    errors = []
    py = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    mf = json.loads((ROOT / "manifest.json").read_text())["version"]
    if py != version:
        errors.append(f"pyproject.toml version is {py}, tag is {version}")
    if mf != version:
        errors.append(f"manifest.json version is {mf}, tag is {version}")
    notes = changelog_section(version)
    if not notes:
        errors.append(f"CHANGELOG.md has no dated '## [{version}] - YYYY-MM-DD' section")
    if errors:
        print("Release check failed:\n  - " + "\n  - ".join(errors))
        return 1
    if "--notes-out" in argv:
        Path(argv[argv.index("--notes-out") + 1]).write_text(notes + "\n")
    print(f"Release check passed for {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
