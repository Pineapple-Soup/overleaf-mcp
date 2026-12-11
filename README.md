# overleaf-mcp

An [MCP](https://modelcontextprotocol.io) server that lets Claude read, edit, compile and
version-control your Overleaf LaTeX projects.

It works through Overleaf's official **Git integration**: each project is cloned to your
machine, Claude edits the local copy, and nothing reaches Overleaf until Claude calls `push`.
Every change is a git commit, so you get full history, diffs, restore points and reverts,
and edits your collaborators make in the Overleaf editor are merged in, not overwritten.

> **Unofficial.** This is a community project. It is not affiliated with or endorsed by
> Overleaf. It needs an Overleaf plan that includes Git integration.

## Why the git bridge

Overleaf has no public REST API. The options, as researched:

| Approach | Reads | Writes | History | Stability |
|---|---|---|---|---|
| **Git integration** (`git.overleaf.com`, token auth) — *used here* | ✅ | ✅ | ✅ full git history | Official, documented |
| GitHub sync | ✅ | ✅ | ✅ | Official, but goes through GitHub and is manual in the editor |
| Session-cookie scraping of the web app / socket.io | ✅ | ⚠️ | ❌ | Unofficial, breaks when the site changes, cookie is a full-account credential |
| Downloading the zip | ✅ | ❌ | ❌ | Read-only |

The git bridge is the only route that is official, writable *and* versioned. Its
constraints, which this server is designed around:

- **Premium feature.** Git integration requires an Overleaf paid plan (or institutional/
  Commons access).
- **Token auth.** Username `git`, password = a Git authentication token from
  *Account Settings → Git integration*. Tokens expire after a year.
- **One branch.** Overleaf only accepts pushes to its single branch (`master`); tags and
  other branches are not stored by Overleaf. Restore points (checkpoints) are therefore kept
  locally and can be backed up to a mirror such as a private GitHub repository.
- **Concurrent editing.** Collaborators may edit in the browser at any time, so `push`
  always fetches and merges first, and reports conflicts instead of forcing.

## Tools

| Area | Tools |
|---|---|
| Projects | `clone_project`, `list_projects`, `status`, `remove_local_clone`, `check_setup` (diagnoses git, token, Overleaf access, LaTeX) |
| Files | `list_files`, `read_file`, `edit_file`, `multi_edit` (several edits, all or nothing), `write_file`, `move_file`, `delete_file`, `import_file`, `search` |
| Reading LaTeX | `outline` (sections, labels, `\input` tree, bibliographies, figures), `read_section` (one section by title), `word_count` (per section and abstract) |
| Checking | `check_document` (undefined references and citations, duplicate labels, missing files and images, unbalanced environments — no TeX needed), `compile` (local latexmk/tectonic/pdflatex, errors mapped to file:line), `view_page` (see a rendered page of the PDF, a PDF figure or an image) |
| References | `bib_search`, `add_bib_entry` (rejects duplicate keys), `rename_label` (updates every `\ref`/`\cref`) |
| Sync | `sync` (pull + merge; lists incoming commits), `commit`, `push`, `abort_merge` |
| History | `log`, `diff` (working tree, or any two commits; `word_diff` for prose), `show_file_at`, `restore_file`, `revert_commit`, `checkpoint`, `list_checkpoints` |
| Backup | `set_mirror`, `push_mirror` (e.g. to a private GitHub repo) |

**Prompts** (slash commands in Claude Desktop and Claude Code): `proofread`,
`fix_compile_errors`, `review_changes` (what collaborators changed since your last sync) and
`presubmission_check`.

Tools carry MCP annotations (read-only / destructive / open-world) so clients can ask for
confirmation on the ones that change Overleaf.

## Install

Works on macOS, Windows and Linux (CI tests all three). You need:

- An Overleaf plan with **Git integration**, and a Git token: Overleaf → *Account
  Settings* → *Git integration* → *Generate token*. Copy it once; it starts with `olp_`.
- **git** on your computer (macOS: `xcode-select --install`; Windows:
  [Git for Windows](https://git-scm.com/download/win)).
- Optional, for `compile`: a TeX distribution (TeX Live, MacTeX, MiKTeX) or
  [tectonic](https://tectonic-typesetting.github.io). Without one, everything else works
  and Overleaf still compiles after you push.

### Claude Desktop (one-click extension)

1. Download `overleaf-mcp-X.Y.Z.mcpb` from the
   [latest release](https://github.com/Pineapple-Soup/overleaf-mcp/releases/latest).
2. In Claude Desktop: *Settings* → *Extensions* → *Advanced settings* → *Install
   Extension…*, and pick the file.
3. Paste your Overleaf Git token when asked. Optionally choose the folder for your
   projects (default `Documents/Overleaf`) and the name to put on Claude's commits.

Claude Desktop installs Python and the dependencies itself using uv. To update, install the
newer `.mcpb` the same way.

To check a download, compare it with `SHA256SUMS.txt` from the same release, or verify its
build provenance with the GitHub CLI:

```bash
gh attestation verify overleaf-mcp-X.Y.Z.mcpb --repo Pineapple-Soup/overleaf-mcp
```

### Claude Code

Requires [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Pineapple-Soup/overleaf-mcp.git
claude mcp add overleaf \
  --env OVERLEAF_GIT_TOKEN=olp_xxxxxxxx \
  -- uv --directory "$PWD/overleaf-mcp" run overleaf-mcp
```

### Claude Desktop (manual config)

If you'd rather not use the extension, add this to `claude_desktop_config.json`
(*Settings* → *Developer* → *Edit Config*) after cloning the repository:

```json
{
  "mcpServers": {
    "overleaf": {
      "command": "uv",
      "args": ["--directory", "/path/to/overleaf-mcp", "run", "overleaf-mcp"],
      "env": { "OVERLEAF_GIT_TOKEN": "olp_xxxxxxxx" }
    }
  }
}
```

### Configuration

The extension's settings map to these environment variables; set them directly for Claude
Code or a manual config.

| Variable | Default | Purpose |
|---|---|---|
| `OVERLEAF_GIT_TOKEN` | — | Overleaf Git authentication token (required for overleaf.com) |
| `OVERLEAF_GIT_URL` | `https://git.overleaf.com` | Git bridge base URL; set it for Overleaf Server Pro |
| `OVERLEAF_WORKSPACE` | `~/.overleaf-mcp/projects` | Where local clones live (compile output goes to `.builds/` inside it) |
| `OVERLEAF_GIT_AUTHOR_NAME` / `_EMAIL` | `Claude (overleaf-mcp)` | Author of commits made by Claude |
| `OVERLEAF_NETWORK_TIMEOUT` | `120` | Seconds for fetch/push/clone |
| `OVERLEAF_COMPILE_TIMEOUT` | `300` | Seconds for a compile |

## Using it

Ask Claude things like:

- "Clone my Overleaf project https://www.overleaf.com/project/64f… as *thesis* and give me
  an outline."
- "Tighten the abstract, compile to check it, show me the diff, then push."
- "What did my co-author change on Overleaf since yesterday?" (`sync` + `log` + `diff`)
- "Checkpoint this as *submitted-v1* and back it up to my GitHub repo."
- "Undo the change to the related-work section from two commits ago."
- "Are there any broken references or missing citations? Fix them."
- "Add this BibTeX entry and cite it in the introduction."
- "Compile and show me page 3: does the table fit?"

Typical flow Claude follows: `sync` → `outline`/`read_section`/`search` → `edit_file` or
`multi_edit` → `check_document` (and `compile` + `view_page` if TeX is installed) → `diff` →
`commit` → `push`.

### Conflicts

If you and Claude edit the same lines, `push` (or `sync`) stops with the list of conflicted
files. Claude edits out the `<<<<<<< ======= >>>>>>>` blocks, then `commit` and `push`
again. `commit` refuses while markers remain. `abort_merge` backs out entirely.

### Backing up to GitHub

```
set_mirror(project="thesis", url="https://github.com/<you>/thesis.git")
push_mirror(project="thesis")
```

The mirror push uses your machine's normal git credentials (the Overleaf token is scoped to
the Overleaf host and is never sent elsewhere). Checkpoints are pushed as tags.

## Security

- The token is passed to git per call through `GIT_CONFIG_*` environment variables as an
  HTTP header **scoped to the Overleaf host**. It is never written to `.git/config`, placed
  on a command line, or shown in tool output (errors are redacted).
- File tools are confined to the project directory; `..` paths and the `.git` directory
  are rejected. Ref arguments are validated so they can't be read as git options.
- Commits run with `--no-verify` and without signing, so repository hooks don't run.
- `import_file` can copy any file the server process can read into a project; the server
  runs locally over stdio with your permissions.

## Development

```bash
uv sync
uv run pytest
```

Tests run end-to-end against a local bare repository standing in for Overleaf (set via
`OVERLEAF_GIT_URL=file://…`), including collaborator edits, merge conflicts, mirror
backup, a real MCP stdio client session, and (when `latexmk` is installed) compiling.

After changing tools, run `uv run python scripts/sync_manifest.py` so the extension
manifest lists them (CI checks this). See [RELEASING.md](RELEASING.md) for publishing a
release and [CHANGELOG.md](CHANGELOG.md) for history.

## License

MIT
