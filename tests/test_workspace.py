"""End-to-end tests against a local bare repository standing in for Overleaf's git bridge."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from overleaf_mcp.config import Config
from overleaf_mcp.gitops import Git
from overleaf_mcp.latex import parse_log
from overleaf_mcp.workspace import Workspace, WorkspaceError, parse_project_ref

PID = "0123456789abcdef01234567"

MAIN = r"""\documentclass{article}
\begin{document}
\section{Introduction}\label{sec:intro}
Hello world.
% \section{Commented out}
\input{chapters/methods}
\bibliography{refs}
\end{document}
"""
METHODS = r"""\section{Methods \emph{and} Data}
\label{sec:methods}
\includegraphics[width=\linewidth]{figures/plot.png}
"""


def sh(*args, cwd=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, env=env).stdout


@pytest.fixture
def env(tmp_path: Path):
    remotes = tmp_path / "overleaf"
    bare = remotes / PID
    sh("init", "--bare", "-b", "master", str(bare))
    seed = tmp_path / "seed"
    sh("clone", str(bare), str(seed))
    (seed / "chapters").mkdir()
    (seed / "main.tex").write_text(MAIN)
    (seed / "chapters" / "methods.tex").write_text(METHODS)
    (seed / "refs.bib").write_text("@article{a, title={A}}\n")
    sh("add", "-A", cwd=seed)
    sh("commit", "-m", "Initial", cwd=seed)
    sh("push", "origin", "master", cwd=seed)
    cfg = Config(token="secret-token", git_base_url=remotes.as_uri(),
                 workspace=tmp_path / "ws" / "projects", author_name="Claude",
                 author_email="c@example.com", network_timeout=30, compile_timeout=60)
    ws = Workspace(cfg)
    ws.clone_project(f"https://www.overleaf.com/project/{PID}", alias="paper")
    return ws, seed


def test_parse_project_ref():
    assert parse_project_ref(PID) == PID
    assert parse_project_ref(f"https://www.overleaf.com/project/{PID}") == PID
    assert parse_project_ref(f"https://git.overleaf.com/{PID}") == PID
    with pytest.raises(WorkspaceError):
        parse_project_ref("not-a-project")


def test_clone_and_list(env):
    ws, _ = env
    projects = ws.list_projects()
    assert projects[0]["alias"] == "paper" and projects[0]["id"] == PID
    files = {f["path"] for f in ws.list_files("paper")}
    assert files == {"main.tex", "chapters/methods.tex", "refs.bib"}
    assert ws.list_files("paper", "*.tex")[0]["path"] in {"main.tex", "chapters/methods.tex"}


def test_token_never_on_disk(env):
    ws, _ = env
    _, root = ws.resolve("paper")
    assert "secret-token" not in (root / ".git" / "config").read_text()


def test_auth_header_scoped_to_overleaf_host():
    cfg = Config(token="tok", git_base_url="https://git.overleaf.com", workspace=Path("/tmp"),
                 author_name="a", author_email="b", network_timeout=1, compile_timeout=1)
    e = Git(cfg)._env()
    keys = [e[f"GIT_CONFIG_KEY_{i}"] for i in range(int(e["GIT_CONFIG_COUNT"]))]
    assert "http.https://git.overleaf.com/.extraHeader" in keys


def test_read_edit_write(env):
    ws, _ = env
    assert "1\t\\documentclass{article}" in ws.read_file("paper", "main.tex")
    assert ws.read_file("paper", "main.tex", 4, 4, line_numbers=False) == "Hello world."
    ws.edit_file("paper", "main.tex", "Hello world.", "Hello, Overleaf.")
    assert "Hello, Overleaf." in ws.read_file("paper", "main.tex")
    with pytest.raises(WorkspaceError, match="not found"):
        ws.edit_file("paper", "main.tex", "nope", "x")
    with pytest.raises(WorkspaceError, match="occurs"):
        ws.edit_file("paper", "main.tex", "section", "x")
    ws.write_file("paper", "chapters/results.tex", "\\section{Results}\n")
    assert ws.status("paper")["uncommitted_changes"]


def test_path_safety(env):
    ws, _ = env
    for bad in ("../escape.tex", ".git/config", "/../../etc/passwd"):
        with pytest.raises(WorkspaceError):
            ws.write_file("paper", bad, "x")


def test_search_and_outline(env):
    ws, _ = env
    hits = ws.search("paper", "section", glob="*.tex")
    assert {h["file"] for h in hits} == {"main.tex", "chapters/methods.tex"}
    o = ws.outline("paper")
    assert o["main_file"] == "main.tex"
    assert [s["title"] for s in o["sections"]] == ["Introduction", r"Methods \emph{and} Data"]
    assert o["sections"][1]["file"] == "chapters/methods.tex"
    assert {l["label"] for l in o["labels"]} == {"sec:intro", "sec:methods"}
    assert o["graphics"][0]["path"] == "figures/plot.png"
    assert o["bibliographies"][0]["files"] == "refs"


def test_commit_push_and_history(env):
    ws, seed = env
    ws.edit_file("paper", "main.tex", "Hello world.", "Hello, Overleaf.")
    d = ws.diff("paper")
    assert "+Hello, Overleaf." in d
    res = ws.push("paper", commit_message="Reword greeting")
    assert res["pushed"] and res["commits"] == 1
    sh("pull", cwd=seed)
    assert "Hello, Overleaf." in (seed / "main.tex").read_text()
    log = ws.log("paper")
    assert log[0]["subject"] == "Reword greeting" and log[1]["subject"] == "Initial"
    assert "Hello world." in ws.show_file_at("paper", "main.tex", log[1]["sha"])
    assert "Hello world." in ws.diff("paper", log[1]["sha"], log[0]["sha"])
    assert ws.push("paper")["pushed"] is False  # nothing left


def test_sync_pulls_collaborator_changes(env):
    ws, seed = env
    (seed / "refs.bib").write_text("@article{b, title={B}}\n")
    sh("commit", "-am", "Edited on Overleaf", cwd=seed)
    sh("push", cwd=seed)
    assert ws.status("paper", fetch=True)["behind"] == 1
    res = ws.sync("paper")
    assert res["ok"] and res["updated"]
    assert "title={B}" in ws.read_file("paper", "refs.bib")


def test_push_merges_non_conflicting_remote_edits(env):
    ws, seed = env
    (seed / "refs.bib").write_text("@article{b}\n")
    sh("commit", "-am", "Overleaf edit", cwd=seed)
    sh("push", cwd=seed)
    ws.edit_file("paper", "main.tex", "Hello world.", "Hi.")
    res = ws.push("paper", commit_message="Local edit")
    assert res["pushed"]
    sh("pull", cwd=seed)
    assert "Hi." in (seed / "main.tex").read_text()


def test_conflict_flow(env):
    ws, seed = env
    (seed / "main.tex").write_text(MAIN.replace("Hello world.", "Remote words."))
    sh("commit", "-am", "Remote", cwd=seed)
    sh("push", cwd=seed)
    ws.edit_file("paper", "main.tex", "Hello world.", "Local words.")
    res = ws.push("paper", commit_message="Local")
    assert res["pushed"] is False and res["conflicts"] == ["main.tex"]
    assert ws.status("paper")["merge_in_progress"]
    with pytest.raises(WorkspaceError, match="Unresolved conflicts"):
        ws.commit("paper", "try")
    text = ws.read_file("paper", "main.tex", line_numbers=False)
    start, end = text.index("<<<<<<<"), text.index(">>>>>>>")
    end = text.index("\n", end) + 1
    ws.write_file("paper", "main.tex", text[:start] + "Merged words.\n" + text[end:])
    assert ws.commit("paper", "Merge Overleaf changes")["committed"]
    assert ws.push("paper")["pushed"]
    sh("pull", cwd=seed)
    assert "Merged words." in (seed / "main.tex").read_text()


def test_abort_merge(env):
    ws, seed = env
    (seed / "main.tex").write_text(MAIN.replace("Hello world.", "Remote."))
    sh("commit", "-am", "Remote", cwd=seed)
    sh("push", cwd=seed)
    ws.edit_file("paper", "main.tex", "Hello world.", "Local.")
    ws.commit("paper", "Local")
    assert ws.sync("paper")["ok"] is False
    assert ws.abort_merge("paper")["aborted"]
    assert "Local." in ws.read_file("paper", "main.tex")


def test_restore_revert_checkpoint(env):
    ws, _ = env
    ws.checkpoint("paper", "draft-1", "first draft")
    ws.edit_file("paper", "main.tex", "Hello world.", "Oops.")
    ws.restore_file("paper", "main.tex")
    assert "Hello world." in ws.read_file("paper", "main.tex")
    ws.edit_file("paper", "main.tex", "Hello world.", "Bad change.")
    sha = ws.commit("paper", "Bad change")["sha"]
    ws.revert_commit("paper", sha)
    assert "Hello world." in ws.read_file("paper", "main.tex")
    assert ws.list_checkpoints("paper")[0]["name"] == "draft-1"
    assert "Hello world." in ws.show_file_at("paper", "main.tex", "draft-1")
    with pytest.raises(WorkspaceError):
        ws.show_file_at("paper", "main.tex", "--output=/tmp/x")


def test_mirror(env, tmp_path):
    ws, _ = env
    mirror = tmp_path / "mirror.git"
    sh("init", "--bare", str(mirror))
    ws.checkpoint("paper", "v1")
    ws.set_mirror("paper", mirror.as_uri())
    ws.push_mirror("paper")
    assert "v1" in sh("tag", cwd=mirror)
    assert "Initial" in sh("log", "--format=%s", "master", cwd=mirror)


def test_remove_refuses_unpushed(env):
    ws, _ = env
    ws.write_file("paper", "new.tex", "x")
    with pytest.raises(WorkspaceError, match="unpushed"):
        ws.remove_local_clone("paper")
    ws.remove_local_clone("paper", force=True)
    assert ws.list_projects() == []


def test_parse_log():
    log = """./main.tex:12: Undefined control sequence.
l.12 \\foo
         bar
LaTeX Warning: Reference `sec:x' on page 1 undefined on input line 7.
Overfull \\hbox (3.0pt too wide) in paragraph at lines 3--4
"""
    r = parse_log(log)
    assert r["errors"][0] == {"file": "main.tex", "line": 12, "message": "Undefined control sequence.",
                              "context": "l.12 \\foo bar"}
    assert r["warnings"][0]["line"] == 7
    assert r["bad_boxes"] == 1


@pytest.mark.skipif(not __import__("shutil").which("latexmk"), reason="latexmk not installed")
def test_compile(env):
    ws, _ = env
    # The fixture references a missing figure and bib; make a self-contained doc.
    ws.write_file("paper", "main.tex", "\\documentclass{article}\n\\begin{document}\nHi \\ref{x}.\n\\end{document}\n")
    ok = ws.compile("paper")
    assert ok["ok"] and ok["pdf"].endswith("main.pdf")
    assert any("undefined" in w["message"] for w in ok["warnings"])
    assert not any(f["path"].endswith((".aux", ".pdf", ".log")) for f in ws.list_files("paper"))
    ws.write_file("paper", "main.tex", "\\documentclass{article}\n\\begin{document}\n\\foo\n\\end{document}\n")
    bad = ws.compile("paper")
    assert not bad["ok"]
    assert bad["errors"][0]["line"] == 3 and "Undefined control sequence" in bad["errors"][0]["message"]
