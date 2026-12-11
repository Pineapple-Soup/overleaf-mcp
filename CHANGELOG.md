# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/Pineapple-Soup/overleaf-mcp/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/Pineapple-Soup/overleaf-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Pineapple-Soup/overleaf-mcp/releases/tag/v0.1.0
