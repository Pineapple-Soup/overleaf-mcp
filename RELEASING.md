# Releasing

Versions follow [Semantic Versioning](https://semver.org). Each release publishes, on the
GitHub Releases page:

| File | What it is |
|---|---|
| `overleaf-mcp-X.Y.Z.mcpb` | Claude Desktop extension |
| `overleaf_mcp-X.Y.Z-py3-none-any.whl`, `overleaf_mcp-X.Y.Z.tar.gz` | Python package |
| `SHA256SUMS.txt` | Checksums of the files above |

The release workflow also records a signed build-provenance attestation for each file, which
anyone can check with `gh attestation verify <file> --repo Pineapple-Soup/overleaf-mcp`.

## Steps

1. Make sure `main` is green in CI.
2. Bump the version in `pyproject.toml`, then refresh the lockfile and manifest:
   ```bash
   uv lock
   uv run python scripts/sync_manifest.py
   ```
3. In `CHANGELOG.md`, move the entries under `[Unreleased]` to a new
   `## [X.Y.Z] - YYYY-MM-DD` section and update the compare links at the bottom.
4. Check everything agrees:
   ```bash
   uv run pytest -q
   uv run python scripts/release_check.py vX.Y.Z
   ```
5. Commit (`Release vX.Y.Z`), then tag and push:
   ```bash
   git tag -a vX.Y.Z -m "vX.Y.Z"
   git push origin main vX.Y.Z
   ```
6. The **Release** workflow re-runs the checks and tests, builds the files above,
   smoke-tests the extension, attests provenance and creates the GitHub release with that
   changelog section as its notes. Tags with a suffix (`v1.0.0-rc.1`) become pre-releases.

Never move or delete a published tag. To fix a bad release, publish a new patch version.

## Building locally

```bash
uv build --out-dir dist
npx @anthropic-ai/mcpb@2.1.2 pack . dist/overleaf-mcp-X.Y.Z.mcpb
uv run python scripts/smoke_test_bundle.py dist/overleaf-mcp-X.Y.Z.mcpb
```
