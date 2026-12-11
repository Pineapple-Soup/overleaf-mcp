"""Check the MCP layer: tools register, and calls work over a real MCP client session."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PID = "fedcba9876543210fedcba98"


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    remotes = tmp_path / "overleaf"
    bare = remotes / PID
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    run = lambda *a, cwd=None: subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *a], cwd=cwd,
                                              check=True, capture_output=True, env=env)
    run("init", "--bare", "-b", "master", str(bare))
    seed = tmp_path / "seed"
    run("clone", str(bare), str(seed))
    (seed / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\n"
                                   "\\section{Intro}\nText.\n\\end{document}\n")
    run("add", "-A", cwd=seed)
    run("commit", "-m", "init", cwd=seed)
    run("push", "origin", "master", cwd=seed)
    return remotes


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_stdio_roundtrip(remote: Path, tmp_path: Path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "overleaf_mcp"],
        env={**os.environ, "OVERLEAF_GIT_URL": remote.as_uri(),
             "OVERLEAF_WORKSPACE": str(tmp_path / "ws" / "projects")},
    )

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                assert {"clone_project", "edit_file", "push", "outline", "diff", "log"} <= names

                async def call(name, **kw):
                    res = await s.call_tool(name, kw)
                    return res

                res = await call("clone_project", project=PID, alias="doc")
                assert not res.is_error, res
                res = await call("outline", project="doc")
                assert "Intro" in res.content[0].text
                res = await call("edit_file", project="doc", path="main.tex",
                                 old_text="Text.", new_text="Better text.")
                assert not res.is_error
                res = await call("push", project="doc", commit_message="Improve intro")
                assert not res.is_error and json.loads(res.content[0].text)["pushed"] is True
                res = await call("read_file", project="doc", path="../../etc/passwd")
                assert res.is_error and "escapes" in res.content[0].text

                # view_page returns a caption plus a real image block.
                import base64, io
                from PIL import Image as PILImage
                buf = io.BytesIO()
                PILImage.new("RGB", (40, 20), "red").save(buf, format="PNG")
                await call("import_file", project="doc", source_path=str(_write(tmp_path / "r.png", buf.getvalue())),
                           dest="figures/r.png")
                res = await call("view_page", project="doc", path="figures/r.png")
                assert not res.is_error, res
                assert [c.type for c in res.content] == ["text", "image"]
                assert res.content[1].mime_type == "image/png"
                img = PILImage.open(io.BytesIO(base64.b64decode(res.content[1].data)))
                assert img.size == (40, 20)

                prompts = {p.name for p in (await s.list_prompts()).prompts}
                assert "presubmission_check" in prompts

    anyio.run(go)
