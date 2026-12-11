"""Cross-platform robustness: encodings, line endings, non-ASCII names, concurrency."""

from __future__ import annotations

import threading

from test_workspace import env, sh  # noqa: F401  (pytest fixture re-use)


def _commit_file(seed, name: str, data: bytes):
    (seed / name).write_bytes(data)
    sh("add", "-A", cwd=seed)
    sh("commit", "-m", f"add {name}", cwd=seed)
    sh("push", cwd=seed)


def test_crlf_file_keeps_its_line_endings(env):
    ws, seed = env
    _commit_file(seed, "win.tex", b"line one\r\nline two\r\nline three\r\n")
    ws.sync("paper")
    ws.edit_file("paper", "win.tex", "line two", "line 2")
    _, root = ws.resolve("paper")
    assert (root / "win.tex").read_bytes() == b"line one\r\nline 2\r\nline three\r\n"
    stat = ws.diff("paper", stat_only=True)
    assert "1 insertion(+), 1 deletion(-)" in stat


def test_multiline_old_text_matches_crlf_file(env):
    ws, seed = env
    _commit_file(seed, "win.tex", b"a\r\nb\r\nc\r\n")
    ws.sync("paper")
    ws.edit_file("paper", "win.tex", "a\nb", "A\nB")
    _, root = ws.resolve("paper")
    assert (root / "win.tex").read_bytes() == b"A\r\nB\r\nc\r\n"


def test_utf8_content_round_trips(env):
    ws, _ = env
    ws.write_file("paper", "maths.tex", "Café — ∑ αβγ 漢字\n")
    ws.edit_file("paper", "maths.tex", "Café", "Caffè")
    _, root = ws.resolve("paper")
    assert (root / "maths.tex").read_bytes() == "Caffè — ∑ αβγ 漢字\n".encode()
    assert "∑" in ws.read_file("paper", "maths.tex")
    assert ws.search("paper", "漢字")[0]["file"] == "maths.tex"


def test_latin1_file_is_not_corrupted(env):
    ws, seed = env
    _commit_file(seed, "old.tex", "R\xe9sum\xe9 and na\xefve\n".encode("latin-1"))
    ws.sync("paper")
    ws.edit_file("paper", "old.tex", "and", "&")
    _, root = ws.resolve("paper")
    assert (root / "old.tex").read_bytes() == "R\xe9sum\xe9 & na\xefve\n".encode("latin-1")


def test_non_ascii_file_names(env):
    ws, _ = env
    ws.write_file("paper", "chapitres/café.tex", "x\n")
    ws.commit("paper", "add café")
    ws.edit_file("paper", "chapitres/café.tex", "x", "y")
    ws.write_file("paper", "other.tex", "y\n")
    st = ws.status("paper")
    # Must be the real name, not git's quoted form "chapitres/caf\303\251.tex".
    assert {c["path"] for c in st["changes"]} == {"chapitres/café.tex", "other.tex"}
    ws.commit("paper", "only café", paths=["chapitres/café.tex"])
    assert [c["path"] for c in ws.status("paper")["changes"]] == ["other.tex"]


def test_parallel_operations_on_one_project_are_serialized(env):
    ws, _ = env
    errors: list[BaseException] = []

    def work(i: int):
        try:
            ws.write_file("paper", f"part{i}.tex", f"{i}\n")
            ws.commit("paper", f"part {i}", paths=[f"part{i}.tex"])
            ws.status("paper")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    subjects = {e["subject"] for e in ws.log("paper", limit=50)}
    assert {f"part {i}" for i in range(8)} <= subjects
    assert not ws.status("paper")["uncommitted_changes"]


def test_write_file_is_atomic_and_keeps_no_temp_files(env):
    ws, _ = env
    ws.write_file("paper", "main.tex", "replaced\n")
    _, root = ws.resolve("paper")
    assert not [p for p in root.iterdir() if p.name.endswith(".tmp")]
