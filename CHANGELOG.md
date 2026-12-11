# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-12-11

### Added
- `check_document`: finds undefined or duplicate labels, citations missing from the
  bibliography, missing `\input` files, images and `.bib` files, unbalanced environments
  and duplicate BibTeX keys, without needing a TeX installation.
- `read_section`: read one section (and its subsections) by title, across `\input` files.
- `word_count`: word counts for the document body, the abstract and each section.
- `multi_edit`: several exact-text edits to one file in one call; all apply or none do.
- `rename_label`: rename a label and update every `\ref`, `\eqref`, `\cref` (including
  lists and `\crefrange`) across the project.
- `bib_search` and `add_bib_entry` (refuses duplicate keys).
- `view_page`: render a page of the compiled PDF, or of a PDF figure or image in the
  project, so Claude can see layout, figures and tables. No system tools needed.
- `check_setup`: diagnoses git, the Overleaf token and access, LaTeX and the workspace,
  with a fix for each problem.
- Prompts (slash commands): `proofread`, `fix_compile_errors`, `review_changes`,
  `presubmission_check`.
- `sync` lists the incoming commits (author, date, message) from Overleaf.

### Fixed
- Windows: files were read and written in the system code page and with CRLF line
  endings, so editing one line rewrote the whole file and could corrupt non-ASCII text.
  Files now keep their encoding and line endings, and writes are atomic.
- Windows: non-ASCII file names from git were garbled, breaking `status`, `commit` with
  paths and conflict lists.
- Non-ASCII file names were reported in git's quoted form (`"caf\303\251.tex"`).
- Parallel tool calls could run git commands on one project at the same time and fail;
  operations on a project are now serialized.
- Deleting a local clone failed on Windows (read-only git objects).

### Changed
- CI runs the tests and the extension smoke test on macOS, Windows and Linux.
- New dependencies: `pypdfium2` and `pillow` (for `view_page`).

## [0.2.0] - 2026-12-11

### Added
- One-click **Claude Desktop extension** (`overleaf-mcp-<version>.mcpb`). Installs from
  Settings → Extensions and asks for your Overleaf Git token in a form; Claude Desktop stores
  it securely and manages Python and dependencies with uv.
- Release process: tagged releases publish the extension, the Python wheel and sdist,
  SHA-256 checksums and build-provenance attestations (see `RELEASING.md`).
- `scripts/sync_manifest.py` keeps the extension manifest's version and tool list in step
  with the code; CI fails if they drift.
- `scripts/smoke_test_bundle.py` runs a built extension the way Claude Desktop does and
  checks clone → edit → push.
- Clear error when `git` is not installed.

### Changed
- Compile output now goes to `<workspace>/.builds/` instead of a `builds/` folder next to
  the workspace.
- Blank or unfilled configuration values are treated as unset, so optional extension
  settings left empty fall back to their defaults.
- The server reports the package version instead of a hard-coded one.
- Tool descriptions are cleaned of docstring indentation, so Claude (and the extension
  manifest) see the same text on every Python version. Previously the manifest check failed
  on Python 3.13.

## [0.1.0] - 2026-12-11

### Added
- Initial MCP server for Overleaf projects via Overleaf's Git integration: clone, read,
  edit, search, outline, local compile, sync/commit/push with conflict handling, history,
  diff, restore, revert, checkpoints and mirror backup.

[Unreleased]: https://github.com/Pineapple-Soup/overleaf-mcp/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/Pineapple-Soup/overleaf-mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Pineapple-Soup/overleaf-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Pineapple-Soup/overleaf-mcp/releases/tag/v0.1.0
