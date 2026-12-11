"""Configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str | None = None) -> str | None:
    """Read an environment variable, treating blanks and unfilled templates as unset.

    Claude Desktop extensions pass optional settings as ``${user_config.x}``; when a
    user leaves one empty the variable may arrive blank or as the literal template.
    """
    value = os.environ.get(name, "").strip()
    if not value or (value.startswith("${") and value.endswith("}")):
        return default
    return value


@dataclass(frozen=True)
class Config:
    #: Overleaf Git authentication token (Account Settings -> Git integration).
    token: str | None
    #: Base URL of the Overleaf git bridge. Override for Overleaf Server Pro.
    git_base_url: str
    #: Where local clones of Overleaf projects are kept.
    workspace: Path
    #: Author identity used for commits made through this server.
    author_name: str
    author_email: str
    #: Seconds to wait for network git operations.
    network_timeout: int
    #: Seconds to wait for a LaTeX compile.
    compile_timeout: int

    @classmethod
    def from_env(cls) -> "Config":
        workspace = Path(
            _env("OVERLEAF_WORKSPACE") or Path.home() / ".overleaf-mcp" / "projects"
        ).expanduser()
        return cls(
            token=_env("OVERLEAF_GIT_TOKEN"),
            git_base_url=_env("OVERLEAF_GIT_URL", "https://git.overleaf.com").rstrip("/"),
            workspace=workspace,
            author_name=_env("OVERLEAF_GIT_AUTHOR_NAME", "Claude (overleaf-mcp)"),
            author_email=_env("OVERLEAF_GIT_AUTHOR_EMAIL", "overleaf-mcp@localhost"),
            network_timeout=int(_env("OVERLEAF_NETWORK_TIMEOUT", "120")),
            compile_timeout=int(_env("OVERLEAF_COMPILE_TIMEOUT", "300")),
        )
