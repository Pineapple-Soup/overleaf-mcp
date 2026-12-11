"""Thin, safe wrapper around the git command-line client.

The Overleaf token is never written to disk or placed on a command line: it is
handed to git as an ``http.<url>.extraHeader`` through the ``GIT_CONFIG_*``
environment variables, scoped to the Overleaf git host only.
"""

from __future__ import annotations

import base64
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import Config


class GitError(RuntimeError):
    pass


@dataclass
class GitResult:
    code: int
    stdout: str
    stderr: str


class Git:
    def __init__(self, config: Config):
        self.config = config

    # ------------------------------------------------------------------ env
    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_AUTHOR_NAME"] = self.config.author_name
        env["GIT_AUTHOR_EMAIL"] = self.config.author_email
        env["GIT_COMMITTER_NAME"] = self.config.author_name
        env["GIT_COMMITTER_EMAIL"] = self.config.author_email
        extra: list[tuple[str, str]] = [
            # Never sign or run hooks from a user's global config on these commits.
            ("commit.gpgsign", "false"),
            # Report non-ASCII file names verbatim instead of as "caf\303\251.tex".
            ("core.quotepath", "false"),
            # Store and check out files byte-for-byte; Git for Windows otherwise converts
            # LF to CRLF on checkout, so every edited line would change ending.
            ("core.autocrlf", "false"),
        ]
        if self.config.token and self.config.git_base_url.startswith("http"):
            basic = base64.b64encode(f"git:{self.config.token}".encode()).decode()
            extra.append(
                (f"http.{self.config.git_base_url}/.extraHeader", f"Authorization: Basic {basic}")
            )
        count = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
        for key, value in extra:
            env[f"GIT_CONFIG_KEY_{count}"] = key
            env[f"GIT_CONFIG_VALUE_{count}"] = value
            count += 1
        env["GIT_CONFIG_COUNT"] = str(count)
        return env

    def _redact(self, text: str) -> str:
        if self.config.token:
            text = text.replace(self.config.token, "***")
        return text

    # ------------------------------------------------------------------ run
    def run(
        self,
        args: list[str],
        cwd: Path | None = None,
        check: bool = True,
        network: bool = False,
        input: str | None = None,
    ) -> GitResult:
        timeout = self.config.network_timeout if network else 60
        try:
            proc = subprocess.run(
                ["git", *args],
                cwd=cwd,
                env=self._env(),
                capture_output=True,
                # git emits UTF-8 (paths, messages); the locale default is cp1252 on Windows.
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                input=input,
            )
        except subprocess.TimeoutExpired as exc:
            raise GitError(f"git {args[0]} timed out after {timeout}s") from exc
        except FileNotFoundError as exc:
            raise GitError(
                "git is not installed or not on PATH. Install it from https://git-scm.com "
                "(on macOS, running `xcode-select --install` also works), then restart Claude."
            ) from exc
        result = GitResult(proc.returncode, self._redact(proc.stdout), self._redact(proc.stderr))
        if check and proc.returncode != 0:
            msg = (result.stderr or result.stdout).strip()
            if "Authentication failed" in msg or "could not read Username" in msg or " 401" in msg:
                msg += (
                    "\n\nHint: check OVERLEAF_GIT_TOKEN. Create a token in Overleaf under "
                    "Account Settings -> Git integration (tokens expire after one year). "
                    "Git access needs an Overleaf premium plan."
                )
            raise GitError(f"git {' '.join(args[:2])} failed: {msg}")
        return result

    def out(self, args: list[str], cwd: Path, **kw) -> str:
        return self.run(args, cwd=cwd, **kw).stdout
