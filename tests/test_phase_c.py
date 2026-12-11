"""Rendering, setup diagnostics, sync detail and prompts."""

from __future__ import annotations

import asyncio
import io
import shutil

import pytest
from PIL import Image

from overleaf_mcp.config import Config
from overleaf_mcp.server import build_server
from overleaf_mcp.workspace import Workspace, WorkspaceError
from test_workspace import PID, env, sh  # noqa: F401


def _pdf_bytes(pages: int = 2) -> bytes:
    buf = io.BytesIO()
    imgs = [Image.new("RGB", (612, 792), c) for c in ("white", "lightblue", "pink")[:pages]]
    imgs[0].save(buf, format="PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


def test_view_page_renders_project_pdf_and_images(env):
    ws, _ = env
    _, root = ws.resolve("paper")
    (root / "figures").mkdir()
    (root / "figures" / "fig.pdf").write_bytes(_pdf_bytes(2))
    out, label = ws.view_page("paper", "figures/fig.pdf", page=2, max_width=600)
    assert out.page == 2 and out.pages == 2 and out.width == 600
    assert "page 2 of 2" in label
    img = Image.open(io.BytesIO(out.data))
    assert img.getpixel((10, 10))[2] > 200            # light blue page rendered
    Image.new("RGBA", (3000, 1000), (255, 0, 0, 128)).save(root / "figures" / "wide.png")
    out, _ = ws.view_page("paper", "figures/wide.png", max_width=1000)
    assert (out.width, out.height) == (1000, 333)
    with pytest.raises(WorkspaceError, match="between 1 and 2"):
        ws.view_page("paper", "figures/fig.pdf", page=5)
    with pytest.raises(WorkspaceError, match="Can't render"):
        ws.view_page("paper", "main.tex")


def test_view_page_needs_a_compile_first(env):
    ws, _ = env
    with pytest.raises(WorkspaceError, match="compile first"):
        ws.view_page("paper")


@pytest.mark.skipif(not shutil.which("latexmk"), reason="latexmk not installed")
def test_view_page_of_compiled_document(env):
    ws, _ = env
    ws.write_file("paper", "main.tex",
                  "\\documentclass{article}\\begin{document}Hello\\newpage World\\end{document}\n")
    assert ws.compile("paper")["ok"]
    out, label = ws.view_page("paper", page=2)
    assert out.pages == 2 and label.startswith("Compiled main.pdf, page 2 of 2")


def test_check_setup_reports_access(env):
    ws, _ = env
    r = ws.check_setup()
    by = {c["check"]: c for c in r["checks"]}
    assert by["git"]["ok"] and by["workspace"]["ok"]
    assert by["overleaf_access"]["ok"] is True          # first cloned project is reachable
    assert r["ok"] is True
    bad = ws.check_setup("ffffffffffffffffffffffff")
    by = {c["check"]: c for c in bad["checks"]}
    assert by["overleaf_access"]["ok"] is False and "fix" in by["overleaf_access"]
    assert bad["ok"] is False


def test_check_setup_without_projects_or_token(tmp_path):
    cfg = Config(token=None, git_base_url="https://git.overleaf.com", workspace=tmp_path / "ws",
                 author_name="a", author_email="b", network_timeout=5, compile_timeout=5)
    r = Workspace(cfg).check_setup()
    by = {c["check"]: c for c in r["checks"]}
    assert by["overleaf_token"]["ok"] is False and "Account Settings" in by["overleaf_token"]["fix"]
    assert by["overleaf_access"]["ok"] is None
    assert r["ok"] is False


def test_sync_lists_incoming_commits(env):
    ws, seed = env
    (seed / "refs.bib").write_text("@misc{x}\n")
    sh("commit", "-am", "Co-author tweak", cwd=seed)
    sh("push", cwd=seed)
    r = ws.sync("paper")
    assert [c["subject"] for c in r["incoming_commits"]] == ["Co-author tweak"]
    assert r["incoming_commits"][0]["author"] == "t"
    assert "diff(" in r["review_hint"]
    assert ws.sync("paper")["incoming_commits"] == []


def test_prompts_are_registered_and_render(tmp_path):
    cfg = Config(token=None, git_base_url="https://git.overleaf.com", workspace=tmp_path / "ws",
                 author_name="a", author_email="b", network_timeout=5, compile_timeout=5)
    server = build_server(cfg)
    names = {p.name for p in asyncio.run(server.list_prompts())}
    assert names == {"proofread", "fix_compile_errors", "review_changes", "presubmission_check"}
    res = asyncio.run(server.get_prompt("proofread", {"project": "thesis", "section": "Intro"}))
    text = res.messages[0].content.text
    assert '"Intro"' in text and '"thesis"' in text and "Don't commit or push" in text
