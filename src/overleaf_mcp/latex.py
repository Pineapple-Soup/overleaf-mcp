"""LaTeX-aware helpers: main-file detection, document outline, local compile, log parsing."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

TEXT_EXTS = {
    ".tex", ".bib", ".cls", ".sty", ".bst", ".bbx", ".cbx", ".txt", ".md", ".csv",
    ".tikz", ".pgf", ".dat", ".ltx", ".latexmkrc", ".def", ".cfg", ".clo", ".dtx",
    ".ins", ".json", ".yaml", ".yml", ".py", ".r", ".m", ".lua", ".gitignore", "",
}

SECTION_LEVELS = {
    "part": 0, "chapter": 1, "section": 2, "subsection": 3,
    "subsubsection": 4, "paragraph": 5,
}

_SECTION_RE = re.compile(
    r"\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\s*(?:\[[^\]]*\])?\s*\{(.*)"
)
_INPUT_RE = re.compile(r"\\(input|include|subfile)\s*\{([^}]+)\}")
_LABEL_RE = re.compile(r"\\label\s*\{([^}]+)\}")
_BIB_RE = re.compile(r"\\(?:bibliography|addbibresource)\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
_GRAPHICS_RE = re.compile(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")


def strip_comment(line: str) -> str:
    """Remove a LaTeX comment (an unescaped %) from a line."""
    out = []
    escaped = False
    for ch in line:
        if ch == "%" and not escaped:
            break
        escaped = ch == "\\" and not escaped
        out.append(ch)
    return "".join(out)


def _balanced(text: str) -> str:
    """Return text up to the brace that closes an already-open group."""
    depth = 1
    for i, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[:i]
    return text


def find_main_files(root: Path) -> list[str]:
    """Files that contain \\documentclass outside a comment, best guess first."""
    candidates = []
    for path in sorted(root.rglob("*.tex")):
        if ".git" in path.parts:
            continue
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        if any(strip_comment(l).lstrip().startswith("\\documentclass") for l in text.splitlines()):
            rel = path.relative_to(root).as_posix()
            # Rank: main.tex first, then root-level files, then the rest.
            score = (0 if path.name == "main.tex" else 1, rel.count("/"), rel)
            candidates.append((score, rel))
    return [rel for _, rel in sorted(candidates)]


def _resolve_tex(root: Path, base_dir: Path, name: str) -> Path | None:
    name = name.strip()
    for base in (root, base_dir):
        for cand in (base / name, base / f"{name}.tex"):
            try:
                cand = cand.resolve()
            except OSError:
                continue
            if cand.is_file() and cand.is_relative_to(root.resolve()):
                return cand
    return None


@dataclass
class Outline:
    sections: list[dict] = field(default_factory=list)
    labels: list[dict] = field(default_factory=list)
    includes: list[dict] = field(default_factory=list)
    bibliographies: list[dict] = field(default_factory=list)
    graphics: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def build_outline(root: Path, main: str) -> Outline:
    """Walk the document from its main file, following \\input/\\include."""
    outline = Outline()
    seen: set[Path] = set()
    root_r = root.resolve()

    def walk(path: Path) -> None:
        if path in seen:
            return
        seen.add(path)
        rel = path.relative_to(root_r).as_posix()
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            return
        for no, raw in enumerate(lines, 1):
            line = strip_comment(raw)
            if "\\" not in line:
                continue
            for m in _SECTION_RE.finditer(line):
                outline.sections.append({
                    "level": SECTION_LEVELS[m.group(1)], "kind": m.group(1),
                    "title": _balanced(m.group(2)).strip(), "file": rel, "line": no,
                })
            for m in _LABEL_RE.finditer(line):
                outline.labels.append({"label": m.group(1), "file": rel, "line": no})
            for m in _BIB_RE.finditer(line):
                outline.bibliographies.append({"files": m.group(1), "file": rel, "line": no})
            for m in _GRAPHICS_RE.finditer(line):
                outline.graphics.append({"path": m.group(1), "file": rel, "line": no})
            for m in _INPUT_RE.finditer(line):
                target = _resolve_tex(root_r, path.parent, m.group(2))
                outline.includes.append({
                    "command": m.group(1), "target": m.group(2), "file": rel, "line": no,
                    "resolved": target.relative_to(root_r).as_posix() if target else None,
                })
                if target:
                    walk(target)
                else:
                    outline.missing.append(m.group(2))

    walk((root / main).resolve())
    return outline


# ---------------------------------------------------------------- compile
def available_engines() -> dict[str, str | None]:
    return {name: shutil.which(name) for name in ("latexmk", "tectonic", "pdflatex", "xelatex", "lualatex")}


_ERR_RE = re.compile(r"^(?P<file>[^:\n]+\.(?:tex|sty|cls|bib|ltx)):(?P<line>\d+): (?P<msg>.*)$")
_WARN_RE = re.compile(
    r"^(?:LaTeX|Package [\w-]+|Class [\w-]+) Warning: (?P<msg>.*?)(?: on input line (?P<line>\d+))?\.?$"
)


def parse_log(log: str, limit: int = 40) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    bad_boxes = 0
    lines = log.splitlines()
    for i, line in enumerate(lines):
        m = _ERR_RE.match(line)
        if m:
            context = " ".join(l.strip() for l in lines[i + 1:i + 3] if l.strip())
            errors.append({"file": m["file"].lstrip("./"), "line": int(m["line"]),
                           "message": m["msg"].strip(), "context": context[:300]})
            continue
        if line.startswith("! ") and not any(e["message"] == line[2:].strip() for e in errors):
            context = " ".join(l.strip() for l in lines[i + 1:i + 3] if l.strip())
            errors.append({"file": None, "line": None, "message": line[2:].strip(),
                           "context": context[:300]})
            continue
        w = _WARN_RE.match(line)
        if w:
            msg = w["msg"]
            # Warnings often wrap onto the next lines.
            j = i + 1
            while j < len(lines) and lines[j].startswith(" ") and len(msg) < 300:
                msg += " " + lines[j].strip()
                j += 1
            warnings.append({"message": msg.strip(), "line": int(w["line"]) if w["line"] else None})
        elif line.startswith(("Overfull \\", "Underfull \\")):
            bad_boxes += 1
    return {
        "errors": errors[:limit],
        "warnings": warnings[:limit],
        "error_count": len(errors),
        "warning_count": len(warnings),
        "bad_boxes": bad_boxes,
    }


def compile_document(root: Path, main: str, outdir: Path, engine: str, timeout: int) -> dict:
    """Compile with a local TeX installation. Returns PDF path and parsed diagnostics."""
    outdir.mkdir(parents=True, exist_ok=True)
    engines = available_engines()
    if engine == "auto":
        engine = next((e for e in ("latexmk", "tectonic", "pdflatex") if engines.get(e)), "")
        if not engine:
            return {"ok": False, "error": (
                "No LaTeX engine found on PATH (looked for latexmk, tectonic, pdflatex). "
                "Install TeX Live / MiKTeX or tectonic to compile locally. Overleaf will "
                "still compile the project after you push.")}
    stem = Path(main).stem
    common = ["-interaction=nonstopmode", "-file-line-error", "-halt-on-error"]
    if engine == "latexmk":
        cmd = ["latexmk", "-pdf", f"-outdir={outdir}", *common, main]
    elif engine in ("latexmk-xelatex", "latexmk-lualatex"):
        flag = "-xelatex" if engine.endswith("xelatex") else "-lualatex"
        cmd = ["latexmk", flag, f"-outdir={outdir}", *common, main]
    elif engine == "tectonic":
        cmd = ["tectonic", "--keep-logs", "--outdir", str(outdir), main]
    elif engine in ("pdflatex", "xelatex", "lualatex"):
        cmd = [engine, f"-output-directory={outdir}", *common, main]
    else:
        return {"ok": False, "error": f"Unknown engine {engine!r}"}
    if not shutil.which(cmd[0]):
        return {"ok": False, "error": f"{cmd[0]} is not installed"}
    try:
        proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                              timeout=timeout, errors="replace")
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Compile timed out after {timeout}s"}
    log_path = outdir / f"{stem}.log"
    log = log_path.read_text(errors="replace") if log_path.exists() else proc.stdout
    pdf = outdir / f"{stem}.pdf"
    result = {
        "ok": proc.returncode == 0 and pdf.exists(),
        "engine": engine,
        "pdf": str(pdf) if pdf.exists() else None,
        "log_file": str(log_path) if log_path.exists() else None,
        **parse_log(log),
    }
    if not result["ok"] and not result["errors"]:
        result["output_tail"] = (proc.stdout + proc.stderr)[-2000:]
    return result
