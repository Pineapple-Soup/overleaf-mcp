"""Static analysis of a LaTeX project: references, citations, files, environments,
sections and word counts. Needs no TeX installation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import bibtex, textio
from .latex import SECTION_LEVELS, _balanced, _resolve_tex, strip_comment

# \ref-family commands; the cref family accepts comma-separated keys.
REF_CMDS = ("ref", "eqref", "pageref", "autoref", "nameref", "vref", "vpageref",
            "cref", "Cref", "cpageref", "Cpageref", "labelcref", "namecref", "nameCref",
            "subref", "hyperref")
_REF_RE = re.compile(r"\\(" + "|".join(REF_CMDS) + r")\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_CREFRANGE_RE = re.compile(r"\\[cC](?:page)?refrange\*?\s*\{([^}]*)\}\s*\{([^}]*)\}")
_CITE_RE = re.compile(
    r"\\(?:[a-zA-Z]*cite[a-zA-Z]*|nocite)\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}")
_LABEL_RE = re.compile(r"\\label\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
_INPUT_RE = re.compile(r"\\(input|include|subfile)\s*\{([^}]+)\}")
_SECTION_RE = re.compile(
    r"\\(part|chapter|section|subsection|subsubsection|paragraph)(\*?)\s*(?:\[[^\]]*\])?\s*\{(.*)")
_BIB_RE = re.compile(r"\\(bibliography|addbibresource)\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
_GRAPHICS_RE = re.compile(r"\\includegraphics\s*\*?\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
_GRAPHICSPATH_RE = re.compile(r"\\graphicspath\s*\{((?:\s*\{[^}]*\})+)\s*\}")
_ENV_RE = re.compile(r"\\(begin|end)\s*\{([^}]+)\}")
VERBATIM_ENVS = {"verbatim", "verbatim*", "lstlisting", "minted", "comment", "Verbatim",
                 "alltt", "filecontents", "filecontents*"}
GRAPHIC_EXTS = ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg")


@dataclass
class Line:
    file: str
    no: int
    text: str       # comment stripped
    raw: str


@dataclass
class Document:
    root: Path
    main: str
    lines: list[Line] = field(default_factory=list)   # in reading order, includes expanded
    files: list[str] = field(default_factory=list)
    missing_inputs: list[dict] = field(default_factory=list)


def walk(root: Path, main: str) -> Document:
    """Read the document from its main file, expanding \\input/\\include in place.
    Comments and the bodies of verbatim-like environments are blanked."""
    root_r = root.resolve()
    doc = Document(root=root, main=main)
    seen: set[Path] = set()

    def visit(path: Path) -> None:
        if path in seen:
            return
        seen.add(path)
        rel = path.relative_to(root_r).as_posix()
        doc.files.append(rel)
        verbatim: str | None = None
        for no, raw in enumerate(textio.read_text(path).splitlines(), 1):
            if verbatim:
                if re.search(r"\\end\s*\{" + re.escape(verbatim) + r"\}", raw):
                    verbatim = None
                doc.lines.append(Line(rel, no, "", raw))
                continue
            text = strip_comment(raw)
            doc.lines.append(Line(rel, no, text, raw))
            for m in _ENV_RE.finditer(text):
                if m.group(1) == "begin" and m.group(2) in VERBATIM_ENVS:
                    if not re.search(r"\\end\s*\{" + re.escape(m.group(2)) + r"\}", text[m.end():]):
                        verbatim = m.group(2)
            for m in _INPUT_RE.finditer(text):
                target = _resolve_tex(root_r, path.parent, m.group(2))
                if target:
                    visit(target)
                else:
                    doc.missing_inputs.append({"file": rel, "line": no, "target": m.group(2)})

    visit((root / main).resolve())
    return doc


def _split_keys(value: str) -> list[str]:
    return [k.strip() for k in value.split(",") if k.strip()]


def _bib_files(doc: Document) -> tuple[list[str], list[dict]]:
    """Bibliography files the document uses (or, if it names none, all .bib files)."""
    named: list[str] = []
    missing: list[dict] = []
    for ln in doc.lines:
        for m in _BIB_RE.finditer(ln.text):
            for name in _split_keys(m.group(2)):
                cand = name if name.endswith(".bib") else f"{name}.bib"
                hit = next((c for c in (cand, str(Path(ln.file).parent / cand))
                            if (doc.root / c).is_file()), None)
                if hit:
                    named.append(Path(hit).as_posix())
                else:
                    missing.append({"file": ln.file, "line": ln.no, "target": cand})
    if named or missing:
        return list(dict.fromkeys(named)), missing
    return sorted(p.relative_to(doc.root).as_posix() for p in doc.root.rglob("*.bib")
                  if ".git" not in p.parts), []


def load_bibliography(root: Path, files: list[str]) -> dict[str, list[tuple[str, bibtex.BibEntry]]]:
    entries: dict[str, list[tuple[str, bibtex.BibEntry]]] = {}
    for f in files:
        for e in bibtex.parse(textio.read_text(root / f)):
            entries.setdefault(e.key, []).append((f, e))
    return entries


def check(root: Path, main: str, include_info: bool = True) -> dict:
    doc = walk(root, main)
    issues: list[dict] = []

    def add(severity: str, kind: str, message: str, file: str | None = None, line: int | None = None):
        issues.append({"severity": severity, "kind": kind, "message": message,
                       "file": file, "line": line})

    labels: dict[str, list[Line]] = {}
    refs: dict[str, list[Line]] = {}
    cites: dict[str, list[Line]] = {}
    graphics_paths = [""]
    env_stack: list[tuple[str, Line]] = []
    in_document = False

    for ln in doc.lines:
        t = ln.text
        if "\\" not in t:
            continue
        for m in _LABEL_RE.finditer(t):
            labels.setdefault(m.group(1).strip(), []).append(ln)
        for m in _REF_RE.finditer(t):
            keys = _split_keys(m.group(2)) if m.group(1)[0] in "cCl" or m.group(1).startswith("name") else [m.group(2).strip()]
            if m.group(1) == "hyperref":
                continue
            for k in keys:
                refs.setdefault(k, []).append(ln)
        for m in _CREFRANGE_RE.finditer(t):
            for k in m.groups():
                refs.setdefault(k.strip(), []).append(ln)
        for m in _CITE_RE.finditer(t):
            for k in _split_keys(m.group(1)):
                cites.setdefault(k, []).append(ln)
        for m in _GRAPHICSPATH_RE.finditer(t):
            graphics_paths += re.findall(r"\{([^}]*)\}", m.group(1))
        for m in _GRAPHICS_RE.finditer(t):
            name = m.group(1).strip()
            base = Path(ln.file).parent
            found = any((root / d / f"{name}{ext}").is_file() or (root / base / d / f"{name}{ext}").is_file()
                        for d in graphics_paths for ext in GRAPHIC_EXTS)
            if not found:
                add("error", "missing_graphic", f"Image not found: {name}", ln.file, ln.no)
        for m in _ENV_RE.finditer(t):
            kind, env = m.group(1), m.group(2).strip()
            if env == "document":
                in_document = kind == "begin"
            if kind == "begin":
                env_stack.append((env, ln))
            elif env_stack and env_stack[-1][0] == env:
                env_stack.pop()
            elif any(e == env for e, _ in env_stack):
                while env_stack and env_stack[-1][0] != env:
                    open_env, open_ln = env_stack.pop()
                    add("error", "unclosed_environment",
                        f"\\begin{{{open_env}}} is closed by \\end{{{env}}} at "
                        f"{ln.file}:{ln.no}", open_ln.file, open_ln.no)
                env_stack.pop()
            else:
                add("error", "unmatched_end", f"\\end{{{env}}} without a matching \\begin", ln.file, ln.no)
    del in_document
    for env, ln in env_stack:
        add("error", "unclosed_environment", f"\\begin{{{env}}} is never closed", ln.file, ln.no)

    for item in doc.missing_inputs:
        add("error", "missing_input", f"Included file not found: {item['target']}", item["file"], item["line"])

    for key, where in labels.items():
        if len(where) > 1:
            locs = ", ".join(f"{w.file}:{w.no}" for w in where)
            add("error", "duplicate_label", f"Label '{key}' is defined {len(where)} times ({locs})",
                where[1].file, where[1].no)
    for key, where in refs.items():
        if key not in labels:
            add("error", "undefined_reference", f"Reference to undefined label '{key}'",
                where[0].file, where[0].no)

    bib_files, missing_bibs = _bib_files(doc)
    for item in missing_bibs:
        add("error", "missing_bibliography", f"Bibliography file not found: {item['target']}",
            item["file"], item["line"])
    bib = load_bibliography(root, bib_files)
    for key, where in bib.items():
        if len(where) > 1:
            add("warning", "duplicate_bib_key",
                f"BibTeX key '{key}' is defined {len(where)} times "
                f"({', '.join(f'{f}:{e.line}' for f, e in where)})", where[1][0], where[1][1].line)
    nocite_all = "*" in cites
    for key, where in cites.items():
        if key != "*" and key not in bib:
            add("error", "undefined_citation", f"Citation key '{key}' is not in "
                f"{', '.join(bib_files) or 'any .bib file'}", where[0].file, where[0].no)

    if include_info:
        for key, where in labels.items():
            if key not in refs:
                add("info", "unused_label", f"Label '{key}' is never referenced", where[0].file, where[0].no)
        if not nocite_all:
            for key, where in bib.items():
                if key not in cites:
                    add("info", "uncited_entry", f"Bibliography entry '{key}' is never cited",
                        where[0][0], where[0][1].line)

    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: (order[i["severity"]], i["file"] or "", i["line"] or 0))
    counts = {s: sum(i["severity"] == s for i in issues) for s in order}
    return {"main_file": main, "files_checked": doc.files, "bibliography_files": bib_files,
            "counts": counts, "labels": len(labels), "citations": len(cites) - nocite_all,
            "issues": issues}


# ---------------------------------------------------------------- sections
@dataclass
class Section:
    kind: str
    level: int
    title: str
    file: str
    line: int
    index: int      # position in Document.lines


def sections(doc: Document) -> list[Section]:
    out = []
    for i, ln in enumerate(doc.lines):
        for m in _SECTION_RE.finditer(ln.text):
            out.append(Section(m.group(1), SECTION_LEVELS[m.group(1)],
                               _balanced(m.group(3)).strip(), ln.file, ln.no, i))
    return out


def find_section(doc: Document, title: str) -> tuple[Section, int]:
    """Return the section matching title and the index (exclusive) where it ends."""
    secs = sections(doc)
    norm = lambda s: " ".join(re.sub(r"\\[a-zA-Z]+\*?|[{}]", " ", s).lower().split())
    want = norm(title)
    exact = [s for s in secs if norm(s.title) == want]
    partial = [s for s in secs if want and want in norm(s.title)]
    hits = exact or partial
    if not hits:
        raise LookupError(f"No section titled {title!r}. Sections: " +
                          "; ".join(s.title for s in secs[:40]))
    if len(hits) > 1:
        raise LookupError(f"{title!r} matches several sections: " +
                          "; ".join(f"{s.title} ({s.file}:{s.line})" for s in hits[:10]) +
                          ". Use a more specific title.")
    sec = hits[0]
    end = len(doc.lines)
    for s in secs:
        if s.index > sec.index and s.level <= sec.level:
            end = s.index
            break
    else:
        for i in range(sec.index, len(doc.lines)):
            if re.search(r"\\end\s*\{document\}|\\bibliography\{|\\printbibliography", doc.lines[i].text):
                end = i
                break
    return sec, end


# ---------------------------------------------------------------- word count
_DROP_ARG_CMDS = re.compile(
    r"\\(?:label|ref|eqref|cref|Cref|autoref|pageref|cite[a-zA-Z]*|[a-zA-Z]*cite|includegraphics|"
    r"input|include|bibliography|bibliographystyle|addbibresource|usepackage|documentclass|"
    r"newcommand|renewcommand|url|href|vspace|hspace|setlength|graphicspath)\*?\s*(?:\[[^\]]*\])*\s*\{[^}]*\}")
_MATH_ENVS = r"equation|align|gather|multline|eqnarray|displaymath|math|split|tikzpicture|tabular\*?|array"
_WORD_RE = re.compile(r"[^\W\d_](?:[\w’'-]*\w)?|\d+(?:[.,]\d+)*")


def count_words(text: str) -> int:
    text = re.sub(r"\\begin\{(" + _MATH_ENVS + r")\*?\}.*?\\end\{\1\*?\}", " ", text, flags=re.S)
    text = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)|\$[^$]*\$", " ", text, flags=re.S)
    text = _DROP_ARG_CMDS.sub(" ", text)
    text = re.sub(r"\\(?:begin|end)\s*\{[^}]*\}(?:\[[^\]]*\])?", " ", text)
    text = re.sub(r"\\[a-zA-Z@]+\*?", " ", text)          # remaining commands, keep their args
    text = re.sub(r"\\.|[{}\[\]~&^_#%]", " ", text)
    return len(_WORD_RE.findall(text))


def word_count(doc: Document) -> dict:
    lines = doc.lines
    start = next((i + 1 for i, ln in enumerate(lines) if re.search(r"\\begin\s*\{document\}", ln.text)), 0)
    stop = next((i for i, ln in enumerate(lines) if re.search(r"\\end\s*\{document\}", ln.text)), len(lines))
    body = lines[start:stop]
    secs = [s for s in sections(doc) if start <= s.index < stop]
    per_section = []
    bounds = [s.index for s in secs] + [stop]
    if secs and secs[0].index > start:
        per_section.append({"title": "(before first section)", "level": None,
                            "words": count_words("\n".join(l.text for l in lines[start:secs[0].index]))})
    for s, end in zip(secs, bounds[1:]):
        heading = count_words(s.title)
        words = count_words("\n".join(l.text for l in lines[s.index:end])) - heading
        per_section.append({"title": s.title, "kind": s.kind, "level": s.level,
                            "file": s.file, "line": s.line, "words": max(words, 0)})
    abstract = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}",
                         "\n".join(l.text for l in body), re.S)
    return {
        "total_words": count_words("\n".join(l.text for l in body)),
        "abstract_words": count_words(abstract.group(1)) if abstract else None,
        "sections": per_section,
        "method": "estimate: text in the document body, excluding math, commands, "
                  "citations, references and comments (texcount may differ slightly)",
    }


# ---------------------------------------------------------------- rename label
def rename_label_in_text(text: str, old: str, new: str) -> tuple[str, int]:
    """Rename a label in \\label and every \\ref-family command. Returns (text, count)."""
    count = 0

    def fix_keys(keys: str) -> str:
        nonlocal count
        parts = keys.split(",")
        for i, p in enumerate(parts):
            if p.strip() == old:
                parts[i] = p.replace(old, new)
                count += 1
        return ",".join(parts)

    def label_sub(m: re.Match) -> str:
        return m.group(0)[: m.start(1) - m.start(0)] + fix_keys(m.group(1)) + m.group(0)[m.end(1) - m.start(0):]

    def ref_sub(m: re.Match) -> str:
        return m.group(0)[: m.start(2) - m.start(0)] + fix_keys(m.group(2)) + m.group(0)[m.end(2) - m.start(0):]

    def range_sub(m: re.Match) -> str:
        s = m.group(0)
        for g in (2, 1):
            a, b = m.start(g) - m.start(0), m.end(g) - m.start(0)
            s = s[:a] + fix_keys(s[a:b]) + s[b:]
        return s

    text = _LABEL_RE.sub(label_sub, text)
    text = _REF_RE.sub(ref_sub, text)
    text = _CREFRANGE_RE.sub(range_sub, text)
    return text, count
