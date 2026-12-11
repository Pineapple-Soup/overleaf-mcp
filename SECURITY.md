# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub's
[private vulnerability reporting](https://github.com/Pineapple-Soup/overleaf-mcp/security/advisories/new)
rather than in a public issue. Include steps to reproduce and the version affected.

## Supported versions

Only the latest release receives fixes.

## Scope notes

- Your Overleaf Git token grants read and write access to every project you can open over
  Git. The server keeps it out of `.git/config`, command lines and tool output; Claude Desktop
  masks the extension's copy in its settings and stores it as a sensitive value.
- Revoke a token at any time in Overleaf under Account Settings → Git integration.
