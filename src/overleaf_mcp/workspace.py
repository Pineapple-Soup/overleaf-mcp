"""Local clones of Overleaf projects and every operation on them.

Everything here is plain Python with no MCP dependency, so it can be tested
directly. ``server.py`` exposes these methods as MCP tools.
"""

from __future__ import annotations

import fnmatch
import functools
import json
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, analysis, bibtex, latex, textio, visual
from .config import Config
from .gitops import Git, GitError

_PROJECT_ID_RE = re.compile(r"^[0-9a-fA-F]{24}$")
_URL_ID_RE = re.compile(r"(?:/project/|git\.overleaf\.com/|/)([0-9a-fA-F]{24})(?:[/?#]|$)")
_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_READ_BYTES = 400_000


class WorkspaceError(RuntimeError):
    pass


def parse_project_ref(value: str) -> str:
    """Accept a bare Overleaf project id, an editor URL or a git URL; return the id."""
    value = value.strip()
    if _PROJECT_ID_RE.match(value):
        return value.lower()
    m = _URL_ID_RE.search(value)
    if m:
        return m.group(1).lower()
    raise WorkspaceError(
        f"{value!r} is not an Overleaf project id or URL. The id is the 24-character "
        "hex string in https://www.overleaf.com/project/<id>."
    )


def _locked(method):
    """Serialize operations on one project.

    The MCP SDK runs tools in worker threads and Claude often calls tools in parallel; two
    git commands on one repository at once fail on ``index.lock`` or interleave state.
    The lock is re-entrant, so e.g. ``push`` can call ``sync`` and ``commit``.
    """
    @functools.wraps(method)
    def wrapper(self, project, *args, **kwargs):
        with self._lock_for(project):
            return method(self, project, *args, **kwargs)
    return wrapper


class Workspace:
    def __init__(self, config: Config, git: Git | None = None):
        self._locks: dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()
        self.config = config
        self.git = git or Git(config)
        self.root = config.workspace
        self.root.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.root / "registry.json"
        self.build_root = self.root / ".builds"

    # ============================================================ registry
    def _load_registry(self) -> dict[str, dict]:
        if self.registry_path.exists():
            return json.loads(textio.read_text(self.registry_path))
        return {}

    def _save_registry(self, reg: dict[str, dict]) -> None:
        with self._locks_guard:
            textio.write(self.registry_path, json.dumps(reg, indent=2, sort_keys=True))

    def _lock_for(self, project: str) -> threading.RLock:
        try:
            key = self._load_registry().get(project, {}).get("id") or parse_project_ref(project)
        except (WorkspaceError, ValueError, OSError):
            key = project
        with self._locks_guard:
            return self._locks.setdefault(key, threading.RLock())

    def _project_dir(self, project_id: str) -> Path:
        return self.root / project_id

    def resolve(self, project: str) -> tuple[str, Path]:
        """Resolve an alias, id or URL to (project_id, local clone path)."""
        reg = self._load_registry()
        if project in reg:
            pid = reg[project]["id"]
        else:
            try:
                pid = parse_project_ref(project)
            except WorkspaceError:
                known = ", ".join(sorted(reg)) or "none yet"
                raise WorkspaceError(
                    f"Unknown project {project!r}. Known aliases: {known}. "
                    "Use clone_project first."
                ) from None
        path = self._project_dir(pid)
        if not (path / ".git").exists():
            raise WorkspaceError(f"Project {project!r} is not cloned yet. Use clone_project first.")
        return pid, path

    def remote_url(self, project_id: str) -> str:
        return f"{self.config.git_base_url}/{project_id}"

    # ============================================================ projects
    def list_projects(self) -> list[dict]:
        reg = self._load_registry()
        aliases = {v["id"]: k for k, v in reg.items()}
        out = []
        for path in sorted(self.root.iterdir()):
            if not (path / ".git").exists():
                continue
            pid = path.name
            last = self.git.run(["log", "-1", "--format=%h %cI %s"], cwd=path, check=False).stdout.strip()
            dirty = bool(self.git.out(["status", "--porcelain"], cwd=path).strip())
            out.append({
                "alias": aliases.get(pid), "id": pid, "path": str(path),
                "last_commit": last, "uncommitted_changes": dirty,
                "editor_url": f"https://www.overleaf.com/project/{pid}",
            })
        return out

    @_locked
    def clone_project(self, project: str, alias: str | None = None) -> dict:
        pid = parse_project_ref(project)
        if alias is not None and not _ALIAS_RE.match(alias):
            raise WorkspaceError("Alias must be 1-64 chars of letters, digits, '.', '_' or '-'.")
        path = self._project_dir(pid)
        if (path / ".git").exists():
            result = {"id": pid, "path": str(path), "cloned": False,
                      "note": "Already cloned; pulled latest changes instead.",
                      "sync": self.sync(pid)}
        else:
            if path.exists():
                textio.rmtree(path)
            self.git.run(["clone", self.remote_url(pid), str(path)], network=True)
            result = {"id": pid, "path": str(path), "cloned": True}
        if alias:
            reg = self._load_registry()
            reg[alias] = {"id": pid, "added": datetime.now(timezone.utc).isoformat()}
            self._save_registry(reg)
            result["alias"] = alias
        result["main_files"] = latex.find_main_files(path)
        result["files"] = len(self.list_files(pid))
        return result

    @_locked
    def remove_local_clone(self, project: str, force: bool = False) -> dict:
        pid, path = self.resolve(project)
        st = self.status(pid)
        if not force and (st["uncommitted_changes"] or st["ahead"]):
            raise WorkspaceError(
                "Local clone has unpushed work (uncommitted changes or commits not on Overleaf). "
                "Push it first, or pass force=true to discard it."
            )
        textio.rmtree(path)
        reg = {k: v for k, v in self._load_registry().items() if v["id"] != pid}
        self._save_registry(reg)
        return {"removed": str(path), "note": "The project on Overleaf is untouched."}

    # ============================================================ paths
    def _safe_path(self, root: Path, rel: str, must_exist: bool = False) -> Path:
        rel = rel.strip().lstrip("/")
        if not rel:
            raise WorkspaceError("Path is empty.")
        p = (root / rel).resolve()
        if not p.is_relative_to(root.resolve()):
            raise WorkspaceError(f"Path {rel!r} escapes the project directory.")
        if ".git" in p.relative_to(root.resolve()).parts:
            raise WorkspaceError("Refusing to touch the .git directory.")
        if must_exist and not p.exists():
            raise WorkspaceError(f"No such file in project: {rel}")
        return p

    @staticmethod
    def _is_text(path: Path) -> bool:
        if path.suffix.lower() not in latex.TEXT_EXTS and path.name not in ("latexmkrc", ".latexmkrc"):
            return False
        with path.open("rb") as fh:
            return b"\0" not in fh.read(8192)

    # ============================================================ files
    @_locked
    def list_files(self, project: str, pattern: str | None = None) -> list[dict]:
        _, root = self.resolve(project)
        out = []
        for p in sorted(root.rglob("*")):
            if not p.is_file() or ".git" in p.relative_to(root).parts:
                continue
            rel = p.relative_to(root).as_posix()
            if pattern and not fnmatch.fnmatch(rel, pattern):
                continue
            out.append({"path": rel, "bytes": p.stat().st_size,
                        "kind": "text" if self._is_text(p) else "binary"})
        return out

    @_locked
    def read_file(self, project: str, path: str, start_line: int | None = None,
                  end_line: int | None = None, line_numbers: bool = True) -> str:
        _, root = self.resolve(project)
        p = self._safe_path(root, path, must_exist=True)
        if p.is_dir():
            raise WorkspaceError(f"{path} is a directory; use list_files.")
        if not self._is_text(p):
            return f"[binary file {path}, {p.stat().st_size} bytes — not shown]"
        if p.stat().st_size > MAX_READ_BYTES and start_line is None:
            raise WorkspaceError(f"{path} is large; read it in parts with start_line/end_line.")
        lines = textio.read_text(p).splitlines()
        start = max(1, start_line or 1)
        end = min(len(lines), end_line or len(lines))
        chunk = lines[start - 1:end]
        if not line_numbers:
            return "\n".join(chunk)
        width = len(str(end))
        header = f"{path} (lines {start}-{end} of {len(lines)})\n" if (start > 1 or end < len(lines)) else ""
        return header + "\n".join(f"{i:>{width}}\t{l}" for i, l in enumerate(chunk, start))

    @_locked
    def write_file(self, project: str, path: str, content: str) -> dict:
        _, root = self.resolve(project)
        p = self._safe_path(root, path)
        existed = p.exists()
        if p.is_dir():
            raise WorkspaceError(f"{path} is a directory.")
        textio.write(p, content, like=textio.read(p) if existed else None)
        return {"path": path, "created": not existed, "bytes": p.stat().st_size}

    @_locked
    def edit_file(self, project: str, path: str, old_text: str, new_text: str,
                  replace_all: bool = False) -> dict:
        _, root = self.resolve(project)
        p = self._safe_path(root, path, must_exist=True)
        original = textio.read(p)
        text = original.text
        old_text = old_text.replace("\r\n", "\n")
        new_text = new_text.replace("\r\n", "\n")
        count = text.count(old_text)
        if not old_text:
            raise WorkspaceError("old_text is empty.")
        if count == 0:
            raise WorkspaceError(f"old_text not found in {path}. Re-read the file and copy the text exactly.")
        if count > 1 and not replace_all:
            raise WorkspaceError(
                f"old_text occurs {count} times in {path}; add surrounding context to make it "
                "unique, or set replace_all=true."
            )
        textio.write(p, text.replace(old_text, new_text) if replace_all
                     else text.replace(old_text, new_text, 1), like=original)
        return {"path": path, "replacements": count if replace_all else 1}

    @_locked
    def multi_edit(self, project: str, path: str, edits: list[dict]) -> dict:
        """Apply several exact-text edits to one file; all succeed or none are written."""
        _, root = self.resolve(project)
        p = self._safe_path(root, path, must_exist=True)
        if not edits:
            raise WorkspaceError("edits is empty.")
        original = textio.read(p)
        text = original.text
        total = 0
        for i, e in enumerate(edits, 1):
            old = str(e.get("old_text", "")).replace("\r\n", "\n")
            new = str(e.get("new_text", "")).replace("\r\n", "\n")
            replace_all = bool(e.get("replace_all", False))
            count = text.count(old) if old else 0
            if count == 0:
                raise WorkspaceError(f"Edit {i}: old_text not found in {path} (after applying "
                                     f"edits 1-{i - 1}). Nothing was changed.")
            if count > 1 and not replace_all:
                raise WorkspaceError(f"Edit {i}: old_text occurs {count} times in {path}; add "
                                     "context or set replace_all. Nothing was changed.")
            text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
            total += count if replace_all else 1
        textio.write(p, text, like=original)
        return {"path": path, "edits": len(edits), "replacements": total}

    @_locked
    def delete_file(self, project: str, path: str) -> dict:
        _, root = self.resolve(project)
        p = self._safe_path(root, path, must_exist=True)
        if p.is_dir():
            textio.rmtree(p)
        else:
            p.unlink()
        return {"deleted": path}

    @_locked
    def move_file(self, project: str, src: str, dest: str) -> dict:
        _, root = self.resolve(project)
        s = self._safe_path(root, src, must_exist=True)
        d = self._safe_path(root, dest)
        if d.exists():
            raise WorkspaceError(f"{dest} already exists.")
        d.parent.mkdir(parents=True, exist_ok=True)
        s.rename(d)
        return {"moved": src, "to": dest}

    @_locked
    def import_file(self, project: str, source_path: str, dest: str) -> dict:
        """Copy a file from the local machine (e.g. a figure) into the project."""
        _, root = self.resolve(project)
        src = Path(source_path).expanduser()
        if not src.is_file():
            raise WorkspaceError(f"No such local file: {source_path}")
        d = self._safe_path(root, dest)
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, d)
        return {"path": dest, "bytes": d.stat().st_size}

    @_locked
    def search(self, project: str, pattern: str, glob: str | None = None,
               regex: bool = False, ignore_case: bool = False, max_results: int = 100) -> list[dict]:
        _, root = self.resolve(project)
        flags = re.IGNORECASE if ignore_case else 0
        rx = re.compile(pattern if regex else re.escape(pattern), flags)
        hits = []
        for f in self.list_files(project):
            if f["kind"] != "text" or (glob and not fnmatch.fnmatch(f["path"], glob)):
                continue
            for no, line in enumerate(textio.read_text(root / f["path"]).splitlines(), 1):
                if rx.search(line):
                    hits.append({"file": f["path"], "line": no, "text": line.strip()[:300]})
                    if len(hits) >= max_results:
                        return hits
        return hits

    # ============================================================ latex
    @_locked
    def outline(self, project: str, main_file: str | None = None) -> dict:
        _, root = self.resolve(project)
        mains = latex.find_main_files(root)
        main = main_file or (mains[0] if mains else None)
        if not main:
            raise WorkspaceError("No file with \\documentclass found; pass main_file.")
        o = latex.build_outline(root, main)
        return {"main_file": main, "other_main_candidates": mains[1:], **o.__dict__}

    @_locked
    def compile(self, project: str, main_file: str | None = None, engine: str = "auto") -> dict:
        pid, root = self.resolve(project)
        mains = latex.find_main_files(root)
        main = main_file or (mains[0] if mains else None)
        if not main:
            raise WorkspaceError("No file with \\documentclass found; pass main_file.")
        self._safe_path(root, main, must_exist=True)
        return {"main_file": main, **latex.compile_document(
            root, main, self.build_root / pid, engine, self.config.compile_timeout)}

    def _main_file(self, root: Path, main_file: str | None) -> str:
        mains = latex.find_main_files(root)
        main = main_file or (mains[0] if mains else None)
        if not main:
            raise WorkspaceError("No file with \\documentclass found; pass main_file.")
        self._safe_path(root, main, must_exist=True)
        return main

    @_locked
    def check_document(self, project: str, main_file: str | None = None,
                       include_info: bool = False) -> dict:
        _, root = self.resolve(project)
        return analysis.check(root, self._main_file(root, main_file), include_info)

    @_locked
    def read_section(self, project: str, title: str, main_file: str | None = None,
                     line_numbers: bool = True) -> str:
        _, root = self.resolve(project)
        doc = analysis.walk(root, self._main_file(root, main_file))
        try:
            sec, end = analysis.find_section(doc, title)
        except LookupError as exc:
            raise WorkspaceError(str(exc)) from None
        chunk = doc.lines[sec.index:end]
        out: list[str] = []
        current = None
        for ln in chunk:
            if ln.file != current:
                out.append(f"--- {ln.file} (from line {ln.no})" if line_numbers else f"--- {ln.file}")
                current = ln.file
            out.append(f"{ln.no:>5}\t{ln.raw}" if line_numbers else ln.raw)
        return "\n".join(out)

    @_locked
    def word_count(self, project: str, main_file: str | None = None) -> dict:
        _, root = self.resolve(project)
        main = self._main_file(root, main_file)
        return {"main_file": main, **analysis.word_count(analysis.walk(root, main))}

    @_locked
    def rename_label(self, project: str, old: str, new: str) -> dict:
        _, root = self.resolve(project)
        old, new = old.strip(), new.strip()
        if not new or re.search(r"[{}\\,%\s]", new):
            raise WorkspaceError("New label must be non-empty, without spaces, commas, braces, % or \\.")
        files = [f["path"] for f in self.list_files(project, "*.tex")]
        texts = {f: textio.read(root / f) for f in files}
        if any(re.search(r"\\label\s*\{" + re.escape(new) + r"\}", t.text) for t in texts.values()):
            raise WorkspaceError(f"Label {new!r} already exists.")
        if not any(re.search(r"\\label\s*\{" + re.escape(old) + r"\}", t.text) for t in texts.values()):
            raise WorkspaceError(f"No \\label{{{old}}} found in the project.")
        changed = {}
        for f, tf in texts.items():
            updated, n = analysis.rename_label_in_text(tf.text, old, new)
            if n:
                textio.write(root / f, updated, like=tf)
                changed[f] = n
        return {"renamed": old, "to": new, "files": changed,
                "occurrences": sum(changed.values())}

    # ---------------------------------------------------------------- bibliography
    def _bib_targets(self, root: Path) -> list[str]:
        try:
            doc = analysis.walk(root, self._main_file(root, None))
            files, _ = analysis._bib_files(doc)
            if files:
                return files
        except WorkspaceError:
            pass
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*.bib")
                      if ".git" not in p.parts)

    @_locked
    def bib_search(self, project: str, query: str | None = None, limit: int = 20) -> dict:
        _, root = self.resolve(project)
        files = self._bib_targets(root)
        bib = analysis.load_bibliography(root, files)
        words = (query or "").lower().split()
        hits = []
        for key, where in bib.items():
            f, e = where[0]
            hay = " ".join([key, *(bibtex.clean(v) for v in e.fields.values())]).lower()
            if all(w in hay for w in words):
                hits.append({**e.summary(), "file": f})
        hits.sort(key=lambda h: (h.get("year", ""), h["key"]), reverse=True)
        return {"bibliography_files": files, "total_entries": len(bib),
                "matches": len(hits), "entries": hits[:max(1, min(limit, 200))]}

    @_locked
    def add_bib_entry(self, project: str, entry: str, bib_file: str | None = None) -> dict:
        _, root = self.resolve(project)
        parsed = bibtex.parse(entry)
        if len(parsed) != 1:
            raise WorkspaceError(f"entry must contain exactly one BibTeX entry (found {len(parsed)}).")
        new = parsed[0]
        targets = self._bib_targets(root)
        existing = analysis.load_bibliography(root, targets)
        if new.key in existing:
            f, e = existing[new.key][0]
            raise WorkspaceError(f"Key {new.key!r} already exists in {f}:{e.line}.")
        target = bib_file or (targets[0] if targets else None)
        if not target:
            raise WorkspaceError("The project has no .bib file; pass bib_file (e.g. references.bib) "
                                 "and add \\bibliography{references} to the document.")
        if not target.endswith(".bib"):
            raise WorkspaceError("bib_file must end in .bib")
        p = self._safe_path(root, target)
        if p.exists():
            tf = textio.read(p)
            text = tf.text.rstrip("\n") + "\n\n" + new.raw.strip() + "\n"
            textio.write(p, text.lstrip("\n"), like=tf)
        else:
            textio.write(p, new.raw.strip() + "\n")
        return {"added": new.key, "file": target, "type": new.type,
                "note": None if target in targets else
                "This .bib file is not referenced by the document yet."}

    @_locked
    def view_page(self, project: str, path: str | None = None, page: int = 1,
                  main_file: str | None = None, max_width: int = 1400) -> tuple[visual.Rendered, str]:
        """Render a page of the compiled PDF, or of a PDF/image file in the project."""
        pid, root = self.resolve(project)
        max_width = max(300, min(int(max_width), 2400))
        try:
            if path is None:
                main = self._main_file(root, main_file)
                pdf = self.build_root / pid / f"{Path(main).stem}.pdf"
                if not pdf.exists():
                    raise WorkspaceError("No compiled PDF yet. Call compile first, or pass path to "
                                         "view a PDF or image file in the project.")
                out = visual.render_pdf_page(pdf, page, max_width)
                label = f"Compiled {pdf.name}, page {out.page} of {out.pages}"
            else:
                p = self._safe_path(root, path, must_exist=True)
                ext = p.suffix.lower()
                if ext == ".pdf":
                    out = visual.render_pdf_page(p, page, max_width)
                    label = f"{path}, page {out.page} of {out.pages}"
                elif ext in visual.IMAGE_EXTS:
                    out = visual.render_image(p, max_width)
                    label = path
                else:
                    raise WorkspaceError(f"Can't render {ext or 'this'} files; supported: PDF and "
                                         + ", ".join(sorted(visual.IMAGE_EXTS)) + ".")
        except visual.RenderError as exc:
            raise WorkspaceError(str(exc)) from None
        return out, f"{label} ({out.width}x{out.height})"

    def check_setup(self, project: str | None = None) -> dict:
        """Diagnose the environment: git, token, Overleaf access, TeX, workspace."""
        import platform
        import sys

        checks: list[dict] = []

        def add(name: str, ok: bool | None, detail: str, fix: str | None = None):
            checks.append({"check": name, "ok": ok, "detail": detail, **({"fix": fix} if fix and not ok else {})})

        try:
            ver = self.git.out(["--version"], cwd=self.root).strip()
            add("git", True, ver)
            git_ok = True
        except GitError as exc:
            add("git", False, str(exc).split(". ")[0], "Install git from https://git-scm.com and restart Claude.")
            git_ok = False
        is_overleaf_com = "git.overleaf.com" in self.config.git_base_url
        add("overleaf_token", bool(self.config.token) or not is_overleaf_com,
            "set" if self.config.token else "not set",
            "Create a token in Overleaf: Account Settings -> Git integration, then add it to "
            "the extension settings or OVERLEAF_GIT_TOKEN.")
        add("overleaf_url", True, self.config.git_base_url)

        target = None
        if project:
            try:
                target = self.resolve(project)[0]
            except WorkspaceError:
                target = parse_project_ref(project)
        else:
            cloned = [p["id"] for p in self.list_projects()]
            target = cloned[0] if cloned else None
        if not git_ok:
            pass
        elif target:
            res = self.git.run(["ls-remote", "--heads", self.remote_url(target)], cwd=self.root,
                               network=True, check=False)
            err = (res.stderr or "").strip().splitlines()
            if res.code == 0:
                add("overleaf_access", True, f"can read project {target} over git")
            else:
                msg = err[-1] if err else f"exit code {res.code}"
                fix = ("Check the token (it expires after a year) and that your plan includes Git "
                       "integration." if any(x in msg for x in ("401", "403", "Authentication", "denied", "Username"))
                       else "Check your internet connection and the project id.")
                add("overleaf_access", False, msg, fix)
        else:
            add("overleaf_access", None, "not tested: pass a project id or URL to test access")

        engines = latex.available_engines()
        found = [k for k, v in engines.items() if v]
        add("latex", bool(found), ", ".join(found) or "no TeX engine on PATH",
            "Optional: install TeX Live / MacTeX / MiKTeX or tectonic to use compile.")
        try:
            probe = self.root / ".write-test"
            probe.write_bytes(b"ok")
            probe.unlink()
            add("workspace", True, str(self.root))
        except OSError as exc:
            add("workspace", False, f"{self.root}: {exc}", "Choose a writable folder for projects.")
        return {
            "ok": all(c["ok"] is not False for c in checks if c["check"] != "latex"),
            "server_version": __version__,
            "python": sys.version.split()[0],
            "platform": platform.platform(terse=True),
            "checks": checks,
        }

    # ============================================================ version control
    def _branch(self, root: Path) -> str:
        return self.git.out(["rev-parse", "--abbrev-ref", "HEAD"], cwd=root).strip()

    def _merging(self, root: Path) -> bool:
        return (root / ".git" / "MERGE_HEAD").exists()

    def _conflicts(self, root: Path) -> list[str]:
        out = self.git.out(["diff", "--name-only", "--diff-filter=U"], cwd=root)
        return [l for l in out.splitlines() if l]

    @staticmethod
    def _has_markers(path: Path) -> bool:
        if not path.is_file():
            return False
        return bool(re.search(r"^(<<<<<<< |>>>>>>> |=======$)", textio.read_text(path), re.M))

    @_locked
    def status(self, project: str, fetch: bool = False) -> dict:
        pid, root = self.resolve(project)
        if fetch:
            self.git.run(["fetch", "origin"], cwd=root, network=True)
        branch = self._branch(root)
        ahead = behind = 0
        counts = self.git.run(["rev-list", "--left-right", "--count", f"HEAD...origin/{branch}"],
                              cwd=root, check=False)
        if counts.code == 0:
            ahead, behind = (int(x) for x in counts.stdout.split())
        porcelain = self.git.out(["status", "--porcelain"], cwd=root)
        changes = [{"status": l[:2].strip(), "path": l[3:]} for l in porcelain.splitlines() if l]
        return {
            "id": pid, "branch": branch,
            "ahead": ahead, "behind": behind,
            "remote_checked": fetch,
            "uncommitted_changes": bool(changes), "changes": changes,
            "merge_in_progress": self._merging(root),
            "conflicts": self._conflicts(root),
            "last_commit": self.git.run(["log", "-1", "--format=%h %cI %an: %s"], cwd=root,
                                        check=False).stdout.strip(),
        }

    @_locked
    def commit(self, project: str, message: str, paths: list[str] | None = None) -> dict:
        _, root = self.resolve(project)
        if not message.strip():
            raise WorkspaceError("Commit message is empty.")
        unresolved = [f for f in self._conflicts(root) if self._has_markers(root / f)]
        if unresolved:
            raise WorkspaceError(
                f"Unresolved conflicts remain in: {', '.join(unresolved)}. "
                "Edit them to remove the <<<<<<< ======= >>>>>>> markers first."
            )
        if paths:
            for rel in paths:
                self._safe_path(root, rel)
            self.git.run(["add", "-A", "--", *paths], cwd=root)
        else:
            self.git.run(["add", "-A"], cwd=root)
        staged = self.git.run(["diff", "--cached", "--quiet"], cwd=root, check=False)
        if staged.code == 0 and not self._merging(root):
            return {"committed": False, "note": "Nothing to commit."}
        self.git.run(["commit", "-m", message, "--no-verify"], cwd=root)
        sha = self.git.out(["rev-parse", "--short", "HEAD"], cwd=root).strip()
        stat = self.git.out(["show", "--stat", "--format=", "HEAD"], cwd=root).strip()
        return {"committed": True, "sha": sha, "stat": stat}

    @_locked
    def sync(self, project: str, commit_message: str | None = None) -> dict:
        """Fetch from Overleaf and merge remote changes into the local clone."""
        _, root = self.resolve(project)
        if self._merging(root):
            raise WorkspaceError(
                "A merge is in progress. Resolve conflicts and commit, or call abort_merge."
            )
        if self.git.out(["status", "--porcelain"], cwd=root).strip():
            if not commit_message:
                raise WorkspaceError(
                    "There are uncommitted local edits. Commit them first, or pass "
                    "commit_message to commit them before syncing."
                )
            self.commit(project, commit_message)
        self.git.run(["fetch", "origin"], cwd=root, network=True)
        branch = self._branch(root)
        before = self.git.out(["rev-parse", "HEAD"], cwd=root).strip()
        incoming = []
        for line in self.git.out(["log", "-n50", "--format=%h%x1f%cI%x1f%an%x1f%s",
                                  f"HEAD..origin/{branch}"], cwd=root).splitlines():
            sha, date, author, subject = line.split("\x1f", 3)
            incoming.append({"sha": sha, "date": date, "author": author, "subject": subject})
        merge = self.git.run(["merge", "--no-edit", f"origin/{branch}"], cwd=root, check=False)
        if merge.code != 0:
            conflicts = self._conflicts(root)
            if conflicts:
                return {
                    "ok": False, "conflicts": conflicts, "incoming_commits": incoming,
                    "note": "Overleaf has changes that conflict with local commits. Edit each "
                            "conflicted file to resolve the <<<<<<< / ======= / >>>>>>> blocks, "
                            "then call commit (and push). Or call abort_merge to back out.",
                }
            raise WorkspaceError(f"Merge failed: {(merge.stderr or merge.stdout).strip()}")
        after = self.git.out(["rev-parse", "HEAD"], cwd=root).strip()
        changed = []
        if before != after:
            changed = self.git.out(["diff", "--name-status", before, after], cwd=root).splitlines()
        return {"ok": True, "updated": before != after, "changed_files": changed,
                "incoming_commits": incoming,
                "review_hint": (f"diff(project, ref=\"{before[:10]}\", ref2=\"HEAD\") shows what "
                                "changed on Overleaf") if before != after else None,
                **{k: v for k, v in self.status(project).items() if k in ("ahead", "behind")}}

    @_locked
    def abort_merge(self, project: str) -> dict:
        _, root = self.resolve(project)
        if not self._merging(root):
            return {"aborted": False, "note": "No merge in progress."}
        self.git.run(["merge", "--abort"], cwd=root)
        return {"aborted": True}

    @_locked
    def push(self, project: str, commit_message: str | None = None) -> dict:
        """Commit (optionally), merge in remote changes, and push to Overleaf."""
        _, root = self.resolve(project)
        committed = None
        if self.git.out(["status", "--porcelain"], cwd=root).strip():
            if not commit_message:
                raise WorkspaceError(
                    "There are uncommitted local edits. Commit them first or pass commit_message."
                )
            committed = self.commit(project, commit_message)
        branch = self._branch(root)
        for attempt in range(2):
            synced = self.sync(project)
            if not synced["ok"]:
                return {"pushed": False, **synced}
            if synced["ahead"] == 0:
                return {"pushed": False, "note": "Nothing to push; Overleaf is up to date.",
                        "committed": committed}
            res = self.git.run(["push", "origin", f"HEAD:{branch}"], cwd=root,
                               network=True, check=False)
            if res.code == 0:
                return {"pushed": True, "commits": synced["ahead"], "committed": committed,
                        "pulled_first": synced["changed_files"]}
            if attempt == 0 and ("rejected" in res.stderr or "fetch first" in res.stderr):
                continue  # someone edited on Overleaf in the meantime; merge and retry once
            raise WorkspaceError(f"Push to Overleaf failed: {res.stderr.strip()}")
        raise WorkspaceError("Push kept being rejected; try again.")

    @_locked
    def diff(self, project: str, ref: str | None = None, ref2: str | None = None,
             path: str | None = None, stat_only: bool = False, word_diff: bool = False) -> str:
        """Diff working tree vs HEAD (default), vs ref, or ref..ref2."""
        _, root = self.resolve(project)
        args = ["diff"]
        if stat_only:
            args.append("--stat")
        if word_diff:
            args.append("--word-diff=plain")
        if ref:
            args.append(self._check_ref(root, ref))
        else:
            # Include untracked files so new files show up in the diff.
            self.git.run(["add", "-A", "--intent-to-add"], cwd=root)
            args.append("HEAD")
        if ref2:
            args.append(self._check_ref(root, ref2))
        if path:
            self._safe_path(root, path)
            args += ["--", path]
        out = self.git.out(args, cwd=root)
        if len(out) > 60_000:
            out = out[:60_000] + "\n... [diff truncated; narrow it with path or stat_only]"
        return out or "(no differences)"

    def _check_ref(self, root: Path, ref: str) -> str:
        if ref.startswith("-"):
            raise WorkspaceError(f"Invalid ref {ref!r}")
        res = self.git.run(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=root, check=False)
        if res.code != 0:
            raise WorkspaceError(f"Unknown commit/ref {ref!r}. Use log to find commit ids.")
        return ref

    @_locked
    def log(self, project: str, path: str | None = None, limit: int = 20) -> list[dict]:
        _, root = self.resolve(project)
        args = ["log", f"-n{max(1, min(limit, 200))}", "--format=%h%x1f%cI%x1f%an%x1f%s", "--shortstat"]
        if path:
            self._safe_path(root, path)
            args += ["--follow", "--", path]
        entries: list[dict] = []
        for line in self.git.out(args, cwd=root).splitlines():
            if "\x1f" in line:
                sha, date, author, subject = line.split("\x1f", 3)
                entries.append({"sha": sha, "date": date, "author": author, "subject": subject})
            elif line.strip() and entries:
                entries[-1]["stat"] = line.strip()
        return entries

    @_locked
    def show_file_at(self, project: str, path: str, ref: str) -> str:
        _, root = self.resolve(project)
        self._safe_path(root, path)
        ref = self._check_ref(root, ref)
        res = self.git.run(["show", f"{ref}:{path}"], cwd=root, check=False)
        if res.code != 0:
            raise WorkspaceError(f"{path} does not exist at {ref}.")
        return res.stdout

    @_locked
    def restore_file(self, project: str, path: str, ref: str = "HEAD") -> dict:
        """Restore a file's content from a commit (default: discard uncommitted edits)."""
        _, root = self.resolve(project)
        self._safe_path(root, path)
        ref = self._check_ref(root, ref)
        self.git.run(["restore", f"--source={ref}", "--staged", "--worktree", "--", path], cwd=root)
        return {"restored": path, "from": ref, "note": "Change is uncommitted; commit to keep it."}

    @_locked
    def revert_commit(self, project: str, sha: str) -> dict:
        _, root = self.resolve(project)
        sha = self._check_ref(root, sha)
        if self.git.out(["status", "--porcelain"], cwd=root).strip():
            raise WorkspaceError("Commit or discard local edits before reverting.")
        res = self.git.run(["revert", "--no-edit", sha], cwd=root, check=False)
        if res.code != 0:
            self.git.run(["revert", "--abort"], cwd=root, check=False)
            raise WorkspaceError(f"Revert of {sha} conflicts with later changes: {res.stderr.strip()}")
        return {"reverted": sha, "new_commit": self.git.out(["rev-parse", "--short", "HEAD"], cwd=root).strip(),
                "note": "Revert is committed locally; push to send it to Overleaf."}

    @_locked
    def checkpoint(self, project: str, name: str, message: str | None = None) -> dict:
        """Create a named local tag (a restore point). Overleaf ignores tags; mirrors keep them."""
        _, root = self.resolve(project)
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$", name) or ".." in name:
            raise WorkspaceError("Checkpoint names: letters, digits, '.', '_', '-', '/'.")
        self.git.run(["tag", "-a", name, "-m", message or name], cwd=root)
        return {"checkpoint": name, "sha": self.git.out(["rev-parse", "--short", "HEAD"], cwd=root).strip()}

    @_locked
    def list_checkpoints(self, project: str) -> list[dict]:
        _, root = self.resolve(project)
        out = self.git.out(["tag", "-l", "--sort=-creatordate",
                            "--format=%(refname:short)\x1f%(objectname:short)\x1f%(creatordate:iso-strict)\x1f%(contents:subject)"],
                           cwd=root)
        return [dict(zip(("name", "sha", "date", "message"), l.split("\x1f"))) for l in out.splitlines() if l]

    # ============================================================ mirror (e.g. GitHub)
    @_locked
    def set_mirror(self, project: str, url: str | None) -> dict:
        _, root = self.resolve(project)
        exists = "mirror" in self.git.out(["remote"], cwd=root).split()
        if url is None:
            if exists:
                self.git.run(["remote", "remove", "mirror"], cwd=root)
            return {"mirror": None}
        if not re.match(r"^(https://|git@|ssh://|file://)", url):
            raise WorkspaceError("Mirror URL must be https://, ssh://, git@ or file://")
        self.git.run(["remote", "set-url" if exists else "add", "mirror", url], cwd=root)
        return {"mirror": url}

    @_locked
    def push_mirror(self, project: str) -> dict:
        _, root = self.resolve(project)
        if "mirror" not in self.git.out(["remote"], cwd=root).split():
            raise WorkspaceError("No mirror configured; call set_mirror first.")
        branch = self._branch(root)
        self.git.run(["push", "mirror", f"HEAD:refs/heads/{branch}"], cwd=root, network=True)
        self.git.run(["push", "mirror", "--tags"], cwd=root, network=True)
        return {"pushed": True, "branch": branch}
