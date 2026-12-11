"""Smoke-test a built .mcpb bundle the way Claude Desktop runs it.

    uv run python scripts/smoke_test_bundle.py dist/overleaf-mcp-X.Y.Z.mcpb

Unpacks the bundle, fills in the manifest's mcp_config (leaving optional settings unset, as a
user who skips them would), starts the server over stdio, and checks that the tools match the
manifest and that clone → edit → push works against a local stand-in for Overleaf.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PID = "5ca1ab1e5ca1ab1e5ca1ab1e"


def git(*args: str, cwd: Path | None = None) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args], cwd=cwd, check=True,
                   capture_output=True, env=env)


def make_remote(tmp: Path) -> Path:
    remotes = tmp / "overleaf"
    git("init", "--bare", "-b", "master", str(remotes / PID))
    seed = tmp / "seed"
    git("clone", str(remotes / PID), str(seed))
    (seed / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n\\section{Intro}\nDraft.\n\\end{document}\n")
    # A tiny 2x1 PNG (red, blue), written as bytes so this script needs no imaging library.
    (seed / "fig.png").write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000020000000108020000007b40e8dd"
        "0000000d49444154789c63f8cf0004ff01070001ffe2239e590000000049454e44ae426082"))
    git("add", "-A", cwd=seed)
    git("commit", "-m", "init", cwd=seed)
    git("push", "origin", "master", cwd=seed)
    return remotes


def substitute(value: str, variables: dict[str, str]) -> str:
    # Unknown variables are left as-is, which is what an unfilled optional setting looks like.
    return re.sub(r"\$\{([^}]+)\}", lambda m: variables.get(m.group(1), m.group(0)), value)


async def run(bundle: Path) -> None:
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        ext = tmp / "extension"
        with zipfile.ZipFile(bundle) as zf:
            zf.extractall(ext)
        manifest = json.loads((ext / "manifest.json").read_text())
        remotes = make_remote(tmp)
        variables = {
            "__dirname": str(ext),
            "HOME": str(tmp / "home"),
            "user_config.overleaf_git_token": "olp_smoke_test",
            # Override git_url to point at the local stand-in; leave the other optional
            # settings unfilled.
            "user_config.git_url": remotes.as_uri(),
            "user_config.workspace": str(tmp / "Documents" / "Overleaf"),
        }
        cfg = manifest["server"]["mcp_config"]
        params = StdioServerParameters(
            command=cfg["command"],
            args=[substitute(a, variables) for a in cfg["args"]],
            env={**os.environ, **{k: substitute(v, variables) for k, v in cfg.get("env", {}).items()}},
        )
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            init = await s.initialize()
            assert init.server_info.version == manifest["version"], (
                f"server reports {init.server_info.version}, manifest says {manifest['version']}")
            names = sorted(t.name for t in (await s.list_tools()).tools)
            assert names == sorted(t["name"] for t in manifest["tools"]), "tools differ from manifest"

            async def call(name: str, **kw):
                res = await s.call_tool(name, kw)
                assert not res.is_error, f"{name} failed: {res.content[0].text}"
                return res.content[0].text

            await call("clone_project", project=f"https://www.overleaf.com/project/{PID}", alias="p")
            assert "Intro" in await call("outline", project="p")
            checked = json.loads(await call("check_document", project="p"))
            assert checked["counts"]["error"] == 0, checked
            # view_page exercises the native PDFium/Pillow wheels installed with the bundle.
            res = await s.call_tool("view_page", {"project": "p", "path": "fig.png"})
            assert not res.is_error, res.content[0].text
            assert [c.type for c in res.content] == ["text", "image"], res.content
            await call("edit_file", project="p", path="main.tex", old_text="Draft.", new_text="Final.")
            pushed = json.loads(await call("push", project="p", commit_message="smoke test"))
            assert pushed["pushed"] is True
            # A list result arrives as one content block per item; the first is the newest commit.
            author = json.loads(await call("log", project="p", limit=1))["author"]
            assert author == "Claude (overleaf-mcp)", f"unfilled author_name leaked: {author!r}"
        assert (tmp / "Documents" / "Overleaf" / PID / "main.tex").exists()
        print(f"OK: {bundle.name} v{manifest['version']}, {len(names)} tools; clone, check, "
              "view_page, edit and push work")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    anyio.run(run, Path(sys.argv[1]).resolve())
