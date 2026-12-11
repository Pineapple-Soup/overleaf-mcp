"""MCP server exposing Overleaf projects (via Overleaf's git bridge) to Claude."""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__
from .config import Config
from .gitops import GitError
from .workspace import Workspace, WorkspaceError

INSTRUCTIONS = """\
Edit Overleaf LaTeX projects through local git clones of Overleaf's git bridge.

Workflow:
1. clone_project once per project (give it a short alias). list_projects shows what is cloned.
   If anything fails to connect, run check_setup.
2. Before editing, call sync to pull changes collaborators made on Overleaf (it lists the
   incoming commits).
3. Explore with outline (structure), read_section (one section by title), search,
   list_files and read_file. bib_search finds references.
4. Change files with edit_file or multi_edit (exact-text replacement; preferred) or
   write_file. add_bib_entry and rename_label handle bibliography and labels safely.
5. Verify: check_document finds undefined references/citations and missing files without
   compiling; compile (needs a local TeX install) reports errors by file and line; view_page
   shows a rendered page so you can check figures and layout; word_count gives lengths.
6. Review with diff, then commit with a clear message, then push to send it to Overleaf.
   Nothing reaches Overleaf until push. push merges remote edits first; if it reports
   conflicts, edit the listed files to resolve the markers, commit, and push again.

Version control: log, diff (any two commits), show_file_at, restore_file, revert_commit,
and checkpoint (named restore points). set_mirror + push_mirror back the project up to
another git remote such as a private GitHub repository.
Always ask the user before push, revert_commit, remove_local_clone, or push_mirror unless
they already asked for it.
"""

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
LOCAL_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
LOCAL_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)
REMOTE_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
REMOTE_READ = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                              open_world_hint=True)


def build_server(config: Config | None = None) -> MCPServer:
    config = config or Config.from_env()
    ws = Workspace(config)
    mcp = MCPServer("overleaf", instructions=INSTRUCTIONS, version=__version__)

    def tool(annotations: ToolAnnotations):
        """Register a tool, turning expected failures into clean tool errors."""
        def deco(fn: Callable[..., Any]):
            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                try:
                    return fn(*args, **kwargs)
                except (WorkspaceError, GitError) as exc:
                    raise ToolError(str(exc)) from exc
            # cleandoc gives the same description on every Python version (3.13+ strips
            # docstring indentation at compile time; earlier versions keep it).
            return mcp.tool(annotations=annotations,
                            description=inspect.cleandoc(fn.__doc__ or ""))(wrapper)
        return deco

    # ------------------------------------------------------------- projects
    @tool(READ)
    def list_projects() -> list[dict]:
        """List Overleaf projects cloned locally, with alias, id, last commit and whether
        there are uncommitted edits."""
        return ws.list_projects()

    @tool(REMOTE_READ)
    def clone_project(project: str, alias: str | None = None) -> dict:
        """Clone an Overleaf project locally so it can be read and edited.

        project: the project id or its URL (https://www.overleaf.com/project/<id>).
        alias: short name to refer to the project by in other tools (e.g. "thesis").
        If already cloned, pulls the latest changes instead."""
        return ws.clone_project(project, alias)

    @tool(READ)
    def status(project: str, check_remote: bool = False) -> dict:
        """Show uncommitted changes, commits not yet pushed (ahead), Overleaf commits not yet
        pulled (behind) and merge conflicts. check_remote=true fetches from Overleaf first."""
        return ws.status(project, fetch=check_remote)

    @tool(LOCAL_DESTRUCTIVE)
    def remove_local_clone(project: str, force: bool = False) -> dict:
        """Delete the local clone (the Overleaf project is untouched). Refuses if there is
        unpushed work unless force=true."""
        return ws.remove_local_clone(project, force)

    @tool(REMOTE_READ)
    def check_setup(project: str | None = None) -> dict:
        """Diagnose problems: git installed, Overleaf token set and working (tested against
        project, or the first cloned one), LaTeX available, workspace writable. Use when
        anything fails to connect or on first use."""
        return ws.check_setup(project)

    # ------------------------------------------------------------- files
    @tool(READ)
    def list_files(project: str, pattern: str | None = None) -> list[dict]:
        """List files in the project. pattern is an optional glob such as "*.tex" or
        "figures/*"."""
        return ws.list_files(project, pattern)

    @tool(READ)
    def read_file(project: str, path: str, start_line: int | None = None,
                  end_line: int | None = None, line_numbers: bool = True) -> str:
        """Read a text file, optionally a line range. Line numbers are prefixed by default
        (they are not part of the file)."""
        return ws.read_file(project, path, start_line, end_line, line_numbers)

    @tool(LOCAL_WRITE)
    def write_file(project: str, path: str, content: str) -> dict:
        """Create or overwrite a file with the full content given. Prefer edit_file for
        changes to an existing file."""
        return ws.write_file(project, path, content)

    @tool(LOCAL_WRITE)
    def edit_file(project: str, path: str, old_text: str, new_text: str,
                  replace_all: bool = False) -> dict:
        """Replace exact text in a file. old_text must match exactly once (include surrounding
        lines to make it unique) unless replace_all=true."""
        return ws.edit_file(project, path, old_text, new_text, replace_all)

    @tool(LOCAL_WRITE)
    def multi_edit(project: str, path: str, edits: list[dict]) -> dict:
        """Apply several exact-text replacements to one file in a single step. Each edit is
        {"old_text": ..., "new_text": ..., "replace_all": false}; they apply in order, and if
        any fails nothing is written."""
        return ws.multi_edit(project, path, edits)

    @tool(LOCAL_DESTRUCTIVE)
    def delete_file(project: str, path: str) -> dict:
        """Delete a file or folder from the project (recoverable from history until pushed)."""
        return ws.delete_file(project, path)

    @tool(LOCAL_WRITE)
    def move_file(project: str, src: str, dest: str) -> dict:
        """Move or rename a file within the project."""
        return ws.move_file(project, src, dest)

    @tool(LOCAL_WRITE)
    def import_file(project: str, source_path: str, dest: str) -> dict:
        """Copy a file from this computer (e.g. a figure or .bib file) into the project at
        dest."""
        return ws.import_file(project, source_path, dest)

    @tool(READ)
    def search(project: str, pattern: str, glob: str | None = None, regex: bool = False,
               ignore_case: bool = False, max_results: int = 100) -> list[dict]:
        """Search text files for a string (or a regex when regex=true). glob limits the files,
        e.g. "*.tex" or "chapters/*.tex"."""
        return ws.search(project, pattern, glob, regex, ignore_case, max_results)

    # ------------------------------------------------------------- latex
    @tool(READ)
    def outline(project: str, main_file: str | None = None) -> dict:
        """Document structure: sections with file and line, labels, \\input/\\include tree,
        bibliography files and figures, following includes from the main file (auto-detected
        by \\documentclass)."""
        return ws.outline(project, main_file)

    @tool(READ)
    def check_document(project: str, main_file: str | None = None,
                       include_info: bool = False) -> dict:
        """Find problems without compiling: undefined or duplicate labels, citations missing
        from the .bib, missing \\input files, images and bibliography files, unbalanced
        \\begin/\\end, duplicate BibTeX keys. include_info=true also lists unused labels and
        uncited entries. Use before pushing."""
        return ws.check_document(project, main_file, include_info)

    @tool(READ)
    def read_section(project: str, title: str, main_file: str | None = None,
                     line_numbers: bool = True) -> str:
        """Read one section (with its subsections) by title, following \\input files. Cheaper
        than reading whole files of a long document. Partial titles work if unambiguous."""
        return ws.read_section(project, title, main_file, line_numbers)

    @tool(READ)
    def word_count(project: str, main_file: str | None = None) -> dict:
        """Estimate words in the document body, the abstract and each section (excluding
        math, commands, citations and comments)."""
        return ws.word_count(project, main_file)

    @tool(LOCAL_WRITE)
    def rename_label(project: str, old: str, new: str) -> dict:
        """Rename a \\label and update every \\ref, \\eqref, \\cref (etc.) that uses it,
        across all .tex files."""
        return ws.rename_label(project, old, new)

    @tool(READ)
    def bib_search(project: str, query: str | None = None, limit: int = 20) -> dict:
        """Search the project's bibliography by words in the key, author, title, year or
        venue (all words must match). No query lists entries, newest first."""
        return ws.bib_search(project, query, limit)

    @tool(LOCAL_WRITE)
    def add_bib_entry(project: str, entry: str, bib_file: str | None = None) -> dict:
        """Add one BibTeX entry (full @type{key, ...} text) to the project's .bib file.
        Rejects keys that already exist. bib_file defaults to the one the document uses."""
        return ws.add_bib_entry(project, entry, bib_file)

    @tool(READ)
    def view_page(project: str, path: str | None = None, page: int = 1,
                  main_file: str | None = None, max_width: int = 1400) -> list:
        """Look at a rendered page: by default a page of the last compiled PDF (call compile
        first); with path, a page of a PDF figure or an image file in the project. Use it to
        check layout, figures, tables and equations visually."""
        rendered, label = ws.view_page(project, path, page, main_file, max_width)
        return [label, Image(data=rendered.data, format=rendered.format)]

    @tool(LOCAL_WRITE)
    def compile(project: str, main_file: str | None = None, engine: str = "auto") -> dict:
        """Compile the document locally and report errors and warnings with file and line.
        engine: auto, latexmk, latexmk-xelatex, latexmk-lualatex, tectonic, pdflatex, xelatex
        or lualatex. Needs a local TeX installation; build files go outside the project."""
        return ws.compile(project, main_file, engine)

    # ------------------------------------------------------------- version control
    @tool(REMOTE_WRITE)
    def sync(project: str, commit_message: str | None = None) -> dict:
        """Pull the latest changes from Overleaf and merge them into the local clone. If there
        are uncommitted edits, pass commit_message to commit them first. Reports conflicts."""
        return ws.sync(project, commit_message)

    @tool(LOCAL_WRITE)
    def commit(project: str, message: str, paths: list[str] | None = None) -> dict:
        """Commit local edits (all, or only the given paths) with a message. Local only;
        use push to send to Overleaf."""
        return ws.commit(project, message, paths)

    @tool(REMOTE_WRITE)
    def push(project: str, commit_message: str | None = None) -> dict:
        """Send committed changes to Overleaf. Merges Overleaf's latest changes first; stops and
        lists conflicts if they overlap. commit_message commits pending edits first."""
        return ws.push(project, commit_message)

    @tool(LOCAL_WRITE)
    def abort_merge(project: str) -> dict:
        """Abandon an in-progress merge that has conflicts, returning to the pre-sync state."""
        return ws.abort_merge(project)

    @tool(READ)
    def diff(project: str, ref: str | None = None, ref2: str | None = None,
             path: str | None = None, stat_only: bool = False, word_diff: bool = False) -> str:
        """Show changes. No refs: uncommitted edits vs last commit. ref: working tree vs that
        commit. ref and ref2: between two commits. word_diff=true suits prose."""
        return ws.diff(project, ref, ref2, path, stat_only, word_diff)

    @tool(READ)
    def log(project: str, path: str | None = None, limit: int = 20) -> list[dict]:
        """Commit history (newest first), optionally for one file. Edits made on Overleaf appear
        as commits once synced."""
        return ws.log(project, path, limit)

    @tool(READ)
    def show_file_at(project: str, path: str, ref: str) -> str:
        """Return a file's content as of a commit, tag or checkpoint."""
        return ws.show_file_at(project, path, ref)

    @tool(LOCAL_DESTRUCTIVE)
    def restore_file(project: str, path: str, ref: str = "HEAD") -> dict:
        """Restore a file to its content at ref. With the default ref (HEAD) this discards
        uncommitted edits to that file."""
        return ws.restore_file(project, path, ref)

    @tool(LOCAL_WRITE)
    def revert_commit(project: str, sha: str) -> dict:
        """Create a new commit that undoes the given commit (history is kept)."""
        return ws.revert_commit(project, sha)

    @tool(LOCAL_WRITE)
    def checkpoint(project: str, name: str, message: str | None = None) -> dict:
        """Tag the current commit as a named restore point, e.g. "submitted-v1"."""
        return ws.checkpoint(project, name, message)

    @tool(READ)
    def list_checkpoints(project: str) -> list[dict]:
        """List named checkpoints, newest first."""
        return ws.list_checkpoints(project)

    @tool(LOCAL_WRITE)
    def set_mirror(project: str, url: str | None = None) -> dict:
        """Set (or with no url, remove) a second git remote, e.g. a private GitHub repository,
        used by push_mirror for backup. Uses this computer's own git credentials."""
        return ws.set_mirror(project, url)

    @tool(REMOTE_WRITE)
    def push_mirror(project: str) -> dict:
        """Push the current branch and all checkpoints to the mirror remote."""
        return ws.push_mirror(project)

    # ------------------------------------------------------------- prompts
    @mcp.prompt(title="Proofread a section")
    def proofread(project: str, section: str) -> str:
        """Proofread one section for grammar, clarity and LaTeX issues."""
        return (
            f"Proofread the section \"{section}\" of the Overleaf project \"{project}\".\n\n"
            "1. Call sync, then read_section to read it.\n"
            "2. Fix spelling, grammar, clarity and consistency. Keep the author's voice and "
            "meaning; don't rewrite content or change technical claims.\n"
            "3. Preserve LaTeX: commands, labels, citations, math and comments stay intact.\n"
            "4. Apply the changes with multi_edit, then show me diff with word_diff=true and a "
            "short summary of what changed and why.\n"
            "5. Don't commit or push until I approve."
        )

    @mcp.prompt(title="Fix compile errors")
    def fix_compile_errors(project: str) -> str:
        """Compile the project and fix the LaTeX errors it reports."""
        return (
            f"Make the Overleaf project \"{project}\" compile cleanly.\n\n"
            "1. Call sync, then check_document and compile.\n"
            "2. For each error, read the lines around it and fix the cause (not just the "
            "symptom). If compile is unavailable (no TeX installed), fix what check_document "
            "reports instead.\n"
            "3. Re-run until there are no errors; mention remaining warnings that matter "
            "(undefined references, missing figures).\n"
            "4. Show me the diff and summarize each fix. Don't push until I approve."
        )

    @mcp.prompt(title="Review collaborators' changes")
    def review_changes(project: str) -> str:
        """Summarize what collaborators changed on Overleaf since the last sync."""
        return (
            f"Review what changed in the Overleaf project \"{project}\" since my last sync.\n\n"
            "1. Call sync and use its incoming_commits and changed_files.\n"
            "2. If something changed, show the changes with diff from the pre-sync commit to "
            "HEAD (word_diff=true).\n"
            "3. Summarize by author and by section: what was added, removed or rewritten, and "
            "anything that looks broken (check_document helps).\n"
            "If nothing changed, just say so."
        )

    @mcp.prompt(title="Pre-submission check")
    def presubmission_check(project: str) -> str:
        """Check a paper is ready to submit: references, citations, figures, length."""
        return (
            f"Do a pre-submission check of the Overleaf project \"{project}\".\n\n"
            "1. Call sync and status (flag uncommitted or unpushed work).\n"
            "2. check_document with include_info=true: report every error and warning, and list "
            "unused labels and uncited entries.\n"
            "3. word_count: report the total, the abstract and the longest sections.\n"
            "4. compile if available and report errors, undefined references and overfull "
            "boxes; use view_page on pages with figures or tables to check they look right.\n"
            "5. End with a short checklist of what to fix. Don't change any files."
        )

    return mcp


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
