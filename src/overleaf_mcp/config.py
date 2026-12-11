"""Configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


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
            os.environ.get("OVERLEAF_WORKSPACE", Path.home() / ".overleaf-mcp" / "projects")
        ).expanduser()
        return cls(
            token=os.environ.get("OVERLEAF_GIT_TOKEN") or None,
            git_base_url=os.environ.get("OVERLEAF_GIT_URL", "https://git.overleaf.com").rstrip("/"),
            workspace=workspace,
            author_name=os.environ.get("OVERLEAF_GIT_AUTHOR_NAME", "Claude (overleaf-mcp)"),
            author_email=os.environ.get("OVERLEAF_GIT_AUTHOR_EMAIL", "overleaf-mcp@localhost"),
            network_timeout=int(os.environ.get("OVERLEAF_NETWORK_TIMEOUT", "120")),
            compile_timeout=int(os.environ.get("OVERLEAF_COMPILE_TIMEOUT", "300")),
        )
