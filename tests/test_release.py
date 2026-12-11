"""Packaging and release consistency."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from overleaf_mcp import __version__
from overleaf_mcp.config import Config

ROOT = Path(__file__).resolve().parent.parent


def test_manifest_in_sync_with_code():
    res = subprocess.run([sys.executable, "scripts/sync_manifest.py", "--check"], cwd=ROOT,
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_versions_agree():
    py = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert json.loads((ROOT / "manifest.json").read_text())["version"] == py
    assert __version__ == py


def test_manifest_env_vars_are_ones_config_reads():
    env = json.loads((ROOT / "manifest.json").read_text())["server"]["mcp_config"]["env"]
    config_src = (ROOT / "src/overleaf_mcp/config.py").read_text()
    for name in env:
        assert f'"{name}"' in config_src, f"{name} is passed by the manifest but never read"


@pytest.mark.parametrize("value", ["", "   ", "${user_config.author_name}"])
def test_blank_or_unfilled_settings_fall_back_to_defaults(monkeypatch, value):
    for name in ("OVERLEAF_GIT_TOKEN", "OVERLEAF_GIT_URL", "OVERLEAF_WORKSPACE",
                 "OVERLEAF_GIT_AUTHOR_NAME", "OVERLEAF_GIT_AUTHOR_EMAIL"):
        monkeypatch.setenv(name, value)
    cfg = Config.from_env()
    assert cfg.token is None
    assert cfg.git_base_url == "https://git.overleaf.com"
    assert cfg.workspace == Path.home() / ".overleaf-mcp" / "projects"
    assert cfg.author_name == "Claude (overleaf-mcp)"


def test_release_check_rejects_mismatched_tag():
    res = subprocess.run([sys.executable, "scripts/release_check.py", "v99.0.0"], cwd=ROOT,
                         capture_output=True, text=True)
    assert res.returncode == 1 and "tag is 99.0.0" in res.stdout
