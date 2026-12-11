"""Lossless, cross-platform text file I/O.

Overleaf projects are UTF-8 with LF line endings, but files may arrive with CRLF or in a
legacy encoding. ``Path.read_text``/``write_text`` would use the platform encoding (cp1252
on Windows) and translate newlines, silently rewriting every line of a file Claude edits.
Here text is decoded explicitly, newlines are normalised to ``\\n`` in memory, and on write
the file's original encoding and line ending are restored. Writes are atomic.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TextFile:
    text: str               # content with "\n" line endings
    encoding: str = "utf-8"
    newline: str = "\n"     # line ending to restore on write


def read(path: Path) -> TextFile:
    data = path.read_bytes()
    try:
        text, encoding = data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        # latin-1 maps every byte, so a round trip is byte-for-byte exact.
        text, encoding = data.decode("latin-1"), "latin-1"
    newline = "\r\n" if "\r\n" in text else "\n"
    return TextFile(text.replace("\r\n", "\n"), encoding, newline)


def read_text(path: Path) -> str:
    """Read for display or analysis; never raises on odd bytes."""
    return read(path).text


def write(path: Path, text: str, like: TextFile | None = None) -> None:
    """Write text atomically, matching the encoding/newlines of ``like`` (default UTF-8, LF)."""
    encoding = like.encoding if like else "utf-8"
    newline = like.newline if like else "\n"
    text = text.replace("\r\n", "\n")
    if newline != "\n":
        text = text.replace("\n", newline)
    try:
        data = text.encode(encoding)
    except UnicodeEncodeError:
        data = text.encode("utf-8")  # new characters a legacy encoding can't hold
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def rmtree(path: Path) -> None:
    """shutil.rmtree that also removes read-only files (git objects on Windows)."""
    import shutil
    import stat
    import sys

    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=onerror)
    else:
        shutil.rmtree(path, onerror=onerror)
