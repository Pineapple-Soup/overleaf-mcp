"""LaTeX-aware tools: checks, sections, word count, labels, bibliography, multi-edit."""

from __future__ import annotations

import pytest

from overleaf_mcp import analysis, bibtex
from overleaf_mcp.workspace import WorkspaceError
from test_workspace import env, sh  # noqa: F401

MAIN = r"""\documentclass{article}
\usepackage{graphicx}
\graphicspath{{figures/}}
\begin{document}
\begin{abstract}
We study things carefully.
\end{abstract}
\section{Introduction}\label{sec:intro}
As shown in Section~\ref{sec:method} and \cref{sec:intro,sec:results}, see \cite{smith2020,ghost2019}.
% \ref{commented:out} \cite{commented}
\input{chapters/method}
\section{Results}\label{sec:results}
\begin{figure}
\includegraphics{plot}
\includegraphics[width=2cm]{missing-figure}
\label{fig:plot}
\end{figure}
\begin{verbatim}
\ref{inside:verbatim} \begin{itemize}
\end{verbatim}
\begin{itemize}
\item unclosed list
\section{Discussion}\label{sec:intro}
Math $x^2 + y$ is not counted. Words: alpha beta.
\bibliography{refs}
\end{document}
"""
METHOD = r"""\section{Method}\label{sec:method}
Our method has \emph{five} words here.
\subsection{Details}
More detail, see Figure~\ref{fig:plot}.
"""
BIB = r"""@article{smith2020, author={Smith, John}, title={A Study}, year={2020}, journal={J. Things}}
@book{knuth84, author={Knuth, Donald}, title={The {\TeX}book}, year={1984}}
@misc{smith2020, title={Duplicate key}}
"""


@pytest.fixture
def paper(env):
    ws, seed = env
    (seed / "main.tex").write_text(MAIN)
    (seed / "chapters" / "method.tex").write_text(METHOD)
    (seed / "refs.bib").write_text(BIB)
    (seed / "figures").mkdir()
    (seed / "figures" / "plot.png").write_bytes(b"\x89PNG\r\n")
    sh("add", "-A", cwd=seed)
    sh("commit", "-m", "paper", cwd=seed)
    sh("push", cwd=seed)
    ws.sync("paper")
    return ws


def kinds(result, severity=None):
    return {(i["kind"], i["message"]) for i in result["issues"]
            if severity is None or i["severity"] == severity}


def test_check_document_finds_real_problems(paper):
    r = paper.check_document("paper")
    found = {k for k, _ in kinds(r)}
    msgs = " | ".join(m for _, m in kinds(r))
    assert r["files_checked"] == ["main.tex", "chapters/method.tex"]
    assert "undefined_citation" in found and "ghost2019" in msgs
    assert "duplicate_label" in found and "sec:intro" in msgs
    assert "missing_graphic" in found and "missing-figure" in msgs
    assert "plot" not in [m.split(": ")[-1] for k, m in kinds(r) if k == "missing_graphic"]
    assert "unclosed_environment" in found and "itemize" in msgs
    assert "duplicate_bib_key" in found
    # Commented-out and verbatim content is ignored; defined refs are not flagged.
    assert "commented" not in msgs and "inside:verbatim" not in msgs
    assert not any(k == "undefined_reference" for k, _ in kinds(r))
    assert r["counts"]["info"] == 0


def test_check_document_info_level(paper):
    r = paper.check_document("paper", include_info=True)
    info = " | ".join(m for _, m in kinds(r, "info"))
    assert "knuth84" in info          # uncited entry
    assert "fig:plot" not in info     # referenced from the included chapter


def test_undefined_reference_and_missing_input(paper):
    paper.edit_file("paper", "main.tex", r"\input{chapters/method}", r"\input{chapters/nope}")
    r = paper.check_document("paper")
    found = {k for k, _ in kinds(r)}
    assert {"missing_input", "undefined_reference"} <= found


def test_read_section_follows_includes_and_subsections(paper):
    text = paper.read_section("paper", "method")
    assert text.startswith("--- chapters/method.tex")
    assert "\\subsection{Details}" in text and "Results" not in text
    # Introduction stops where the included file starts the next \section.
    intro = paper.read_section("paper", "Introduction", line_numbers=False)
    assert intro.splitlines()[-1] == "\\input{chapters/method}"
    assert "Our method" not in intro
    with pytest.raises(WorkspaceError, match="No section"):
        paper.read_section("paper", "Conclusion")


def test_read_section_ambiguous(paper):
    paper.write_file("paper", "main.tex", MAIN.replace(r"\section{Discussion}", r"\section{Results again}"))
    with pytest.raises(WorkspaceError, match="several"):
        paper.read_section("paper", "result")
    assert "Results again" not in paper.read_section("paper", "Results")  # exact title wins


def test_word_count(paper):
    r = paper.word_count("paper")
    by_title = {s["title"]: s["words"] for s in r["sections"]}
    assert r["abstract_words"] == 4
    assert by_title["Method"] == 6          # "Our method has five words here."
    assert r["total_words"] > 20
    assert analysis.count_words(r"Math $x^2 + y$ and \cite{a} \textbf{bold} text.") == 4


def test_rename_label_updates_all_uses(paper):
    r = paper.rename_label("paper", "sec:method", "sec:approach")
    assert r["files"] == {"main.tex": 1, "chapters/method.tex": 1}
    assert "\\label{sec:approach}" in paper.read_file("paper", "chapters/method.tex", line_numbers=False)
    paper.rename_label("paper", "sec:results", "sec:findings")
    main = paper.read_file("paper", "main.tex", line_numbers=False)
    assert "\\cref{sec:intro,sec:findings}" in main
    with pytest.raises(WorkspaceError, match="already exists"):
        paper.rename_label("paper", "fig:plot", "sec:approach")
    with pytest.raises(WorkspaceError):
        paper.rename_label("paper", "fig:plot", "bad label")


def test_rename_label_in_text_edge_cases():
    text = r"\label{a}\ref{a}\ref{ab}\cref{b, a}\crefrange{a}{c}\eqref{a}"
    out, n = analysis.rename_label_in_text(text, "a", "z")
    assert out == r"\label{z}\ref{z}\ref{ab}\cref{b, z}\crefrange{z}{c}\eqref{z}"
    assert n == 5


def test_bib_search_and_add(paper):
    r = paper.bib_search("paper", "knuth tex")
    assert [e["key"] for e in r["entries"]] == ["knuth84"]
    assert r["bibliography_files"] == ["refs.bib"]
    assert paper.bib_search("paper")["total_entries"] == 2
    added = paper.add_bib_entry("paper", "@inproceedings{lee2021,\n  title={New},\n  year={2021}\n}")
    assert added == {"added": "lee2021", "file": "refs.bib", "type": "inproceedings", "note": None}
    assert paper.bib_search("paper", "lee2021")["matches"] == 1
    with pytest.raises(WorkspaceError, match="already exists"):
        paper.add_bib_entry("paper", "@misc{knuth84, title={x}}")
    with pytest.raises(WorkspaceError, match="exactly one"):
        paper.add_bib_entry("paper", "not bibtex")
    # The new citation is no longer undefined once cited.
    paper.edit_file("paper", "main.tex", "Words: alpha beta.", r"Words \cite{lee2021}.")
    assert "lee2021" not in str(paper.check_document("paper")["issues"])


def test_multi_edit_is_all_or_nothing(paper):
    before = paper.read_file("paper", "chapters/method.tex", line_numbers=False)
    with pytest.raises(WorkspaceError, match="Edit 2"):
        paper.multi_edit("paper", "chapters/method.tex", [
            {"old_text": "Our method", "new_text": "Our approach"},
            {"old_text": "does not exist", "new_text": "x"},
        ])
    assert paper.read_file("paper", "chapters/method.tex", line_numbers=False) == before
    r = paper.multi_edit("paper", "chapters/method.tex", [
        {"old_text": "Our method", "new_text": "Our approach"},
        {"old_text": "Our approach has", "new_text": "Our approach uses"},  # sees edit 1
        {"old_text": "e", "new_text": "E", "replace_all": True},
    ])
    assert r["edits"] == 3 and r["replacements"] > 3


def test_bibtex_parser_handles_common_syntax():
    entries = bibtex.parse('@string{j="J"}\n@article{a, title={T {x}}, journal=j # " X"}\n'
                           '@comment{skip}\n@book(b, title="Q")')
    assert [(e.key, e.fields.get("title")) for e in entries] == [("a", "T {x}"), ("b", "Q")]
