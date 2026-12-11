"""A small, dependency-free BibTeX reader: enough to list, search and add entries."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_ENTRY_START = re.compile(r"@\s*([A-Za-z]+)\s*([{(])", re.M)
_NON_ENTRIES = {"comment", "string", "preamble"}


@dataclass
class BibEntry:
    type: str
    key: str
    fields: dict[str, str] = field(default_factory=dict)
    line: int = 0
    raw: str = ""

    def summary(self) -> dict:
        out = {"key": self.key, "type": self.type, "line": self.line}
        for name in ("author", "title", "year", "journal", "booktitle", "doi"):
            if name in self.fields:
                out[name] = clean(self.fields[name])
        return out


def clean(value: str) -> str:
    """Strip braces and collapse whitespace for display."""
    return " ".join(value.replace("{", "").replace("}", "").split())


def _matching(text: str, start: int, open_ch: str) -> int:
    """Index of the bracket closing the one at text[start], or -1.

    Like BibTeX, braces always nest (a backslash does not escape them). For an entry
    delimited by parentheses, parentheses inside braces are ignored.
    """
    depth = braces = 0
    for i in range(start, len(text)):
        ch = text[i]
        if open_ch == "{":
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i
        else:
            if ch == "{":
                braces += 1
            elif ch == "}":
                braces -= 1
            elif braces == 0 and ch == "(":
                depth += 1
            elif braces == 0 and ch == ")":
                depth -= 1
                if depth == 0:
                    return i
    return -1


def _parse_value(body: str, i: int) -> tuple[str, int]:
    """Parse one field value (braced, quoted, number or macro, joined with #)."""
    parts = []
    while True:
        while i < len(body) and body[i].isspace():
            i += 1
        if i >= len(body):
            break
        ch = body[i]
        if ch == "{":
            end = _matching(body, i, "{")
            end = len(body) - 1 if end < 0 else end
            parts.append(body[i + 1:end])
            i = end + 1
        elif ch == '"':
            j = i + 1
            depth = 0
            while j < len(body):
                if body[j] == "{":
                    depth += 1
                elif body[j] == "}":
                    depth -= 1
                elif body[j] == '"' and depth == 0:
                    break
                j += 1
            parts.append(body[i + 1:j])
            i = j + 1
        else:
            m = re.match(r"[^,#\s]+", body[i:])
            token = m.group(0) if m else ""
            parts.append(token)
            i += max(len(token), 1)
        while i < len(body) and body[i].isspace():
            i += 1
        if i < len(body) and body[i] == "#":
            i += 1
            continue
        break
    return "".join(parts), i


def parse(text: str) -> list[BibEntry]:
    entries: list[BibEntry] = []
    pos = 0
    while True:
        m = _ENTRY_START.search(text, pos)
        if not m:
            break
        etype = m.group(1).lower()
        end = _matching(text, m.end() - 1, m.group(2))
        if end < 0:
            break
        pos = end + 1
        if etype in _NON_ENTRIES:
            continue
        body = text[m.end():end]
        km = re.match(r"\s*([^,\s]+)\s*,", body)
        if not km:
            continue
        entry = BibEntry(type=etype, key=km.group(1), line=text.count("\n", 0, m.start()) + 1,
                         raw=text[m.start():end + 1])
        i = km.end()
        while i < len(body):
            fm = re.compile(r"\s*([A-Za-z][\w:.+-]*)\s*=\s*").match(body, i)
            if not fm:
                break
            value, i = _parse_value(body, fm.end())
            entry.fields[fm.group(1).lower()] = value.strip()
            while i < len(body) and body[i] in ", \t\r\n":
                i += 1
        entries.append(entry)
    return entries
