"""Keep manifest.json in step with the code: version from pyproject, tools from the server.

    uv run python scripts/sync_manifest.py           # rewrite manifest.json
    uv run python scripts/sync_manifest.py --check   # exit 1 if it is out of date (CI)
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "manifest.json"


def expected_manifest() -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from overleaf_mcp.config import Config
    from overleaf_mcp.server import build_server

    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    with tempfile.TemporaryDirectory() as tmp:  # building the server creates its workspace
        cfg = Config(token=None, git_base_url="https://git.overleaf.com",
                     workspace=Path(tmp) / "ws", author_name="x", author_email="x",
                     network_timeout=1, compile_timeout=1)
        server = build_server(cfg)
        tools = asyncio.run(server.list_tools())
        prompts = []
        for pr in sorted(asyncio.run(server.list_prompts()), key=lambda p: p.name):
            names = [a.name for a in pr.arguments or []]
            # Render with the manifest's own placeholders so the text matches the server's.
            result = asyncio.run(server.get_prompt(
                pr.name, {n: "${arguments." + n + "}" for n in names}))
            text = "\n\n".join(m.content.text for m in result.messages)
            prompts.append({"name": pr.name, "description": pr.description or "",
                            "arguments": names, "text": text})
    manifest = json.loads(MANIFEST.read_text())
    manifest["version"] = version
    manifest["prompts"] = prompts
    manifest["tools"] = [
        # First paragraph, whitespace collapsed, so the output is identical on every Python.
        {"name": t.name, "description": " ".join((t.description or "").strip().split("\n\n")[0].split())}
        for t in sorted(tools, key=lambda t: t.name)
    ]
    return manifest


def render(manifest: dict) -> str:
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    want = render(expected_manifest())
    if "--check" in sys.argv:
        if MANIFEST.read_text() != want:
            print("manifest.json is out of date; run: uv run python scripts/sync_manifest.py")
            return 1
        return 0
    MANIFEST.write_text(want)
    print(f"Updated {MANIFEST.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
