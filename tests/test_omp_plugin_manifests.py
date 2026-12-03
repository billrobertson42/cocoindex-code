"""OMP marketplace/plugin manifests stay valid, launch `ccd mcp`, and declare index hooks.

Modified in this fork: the fork's names (`ccd`, `.cocoindex_doc`, COCOINDEX_DOC_DIR)
are pinned as literals, and upstream's (`ccc`, `.cocoindex_code`, COCOINDEX_CODE_DIR)
are planted as decoys that must be ignored.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

_FORK_DIR = ".cocoindex_doc"
_UPSTREAM_DIR = ".cocoindex_code"


def test_omp_marketplace_catalog_points_at_repo_root() -> None:
    catalog = json.loads((REPO_ROOT / ".omp-plugin" / "marketplace.json").read_text())
    assert catalog["name"] == "cocoindex-doc"
    assert catalog["owner"]["name"] == "billrobertson42"
    assert catalog["plugins"][0]["name"] == "cocoindex-doc"
    assert catalog["plugins"][0]["source"] == "./"


def test_omp_plugin_manifest_replaces_mcp_with_ccd_mcp() -> None:
    manifest = json.loads((REPO_ROOT / ".omp-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "cocoindex-doc"
    assert manifest["mcpServers"] == "./.mcp.json"
    mcp = json.loads((REPO_ROOT / ".mcp.json").read_text())
    assert mcp["mcpServers"] == {"cocoindex-doc": {"command": "ccd", "args": ["mcp"]}}


def test_claude_plugin_manifests_use_fork_name() -> None:
    manifest = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "cocoindex-doc"
    catalog = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text())
    assert catalog["name"] == "cocoindex-doc"
    assert [p["name"] for p in catalog["plugins"]] == ["cocoindex-doc"]


def test_omp_package_declares_ccc_index_extension() -> None:
    package = json.loads((REPO_ROOT / "package.json").read_text())
    entries = package["omp"]["extensions"]
    assert entries == ["./extensions/ccc-index.ts"]
    extension = REPO_ROOT / "extensions" / "ccc-index.ts"
    assert extension.is_file()
    source = extension.read_text()
    assert 'pi.on("session_start"' in source
    assert 'pi.on("tool_result"' in source


def test_claude_hooks_cover_session_start_and_post_edit() -> None:
    hooks = json.loads((REPO_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    assert "SessionStart" in hooks
    assert "PostToolUse" in hooks
    matcher = hooks["PostToolUse"][0]["matcher"]
    assert "Edit" in matcher
    assert "Write" in matcher
    # One command for both events: the behavior tests below run each, but only
    # equality keeps a fix to one from silently missing the other.
    commands = _hook_commands()
    assert commands["PostToolUse"] == commands["SessionStart"]


def _hook_commands() -> dict[str, str]:
    hooks = json.loads((REPO_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    return {
        event: h["command"] for event, entries in hooks.items() for e in entries for h in e["hooks"]
    }


class _FakeBins:
    """A fake `ccd`, and an upstream decoy `ccc` in a separate dir, each logging
    where it ran."""

    def __init__(self, tmp_path: Path) -> None:
        self.ccd_dir = tmp_path / "bin"
        self.ccc_dir = tmp_path / "upstream_bin"
        self.ccd_log = tmp_path / "ccd.log"
        self.ccc_log = tmp_path / "ccc.log"
        for bin_dir, name, log in (
            (self.ccd_dir, "ccd", self.ccd_log),
            (self.ccc_dir, "ccc", self.ccc_log),
        ):
            bin_dir.mkdir()
            fake = bin_dir / name
            fake.write_text(f'#!/bin/sh\necho "$PWD $*" >> "{log}"\n')
            fake.chmod(0o755)

    def ccd_runs(self) -> list[str]:
        return self.ccd_log.read_text().splitlines() if self.ccd_log.exists() else []


def _write_settings(directory: Path, name: str = "settings.yml") -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text("include_patterns: []\n")


def _home_with_stale_project(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A HOME with project settings in its user settings dir, plus a real project
    below it and an upstream-only project (``.cocoindex_code/settings.yml`` only).
    Returns (home, project, upstream_project).
    """
    home = tmp_path / "home"
    (home / _FORK_DIR).mkdir(parents=True)
    (home / _FORK_DIR / "global_settings.yml").write_text("embedding: {model: x}\n")
    _write_settings(home / _FORK_DIR)
    _write_settings(home / _UPSTREAM_DIR)
    project = home / "project"
    _write_settings(project / _FORK_DIR)
    _write_settings(project / _UPSTREAM_DIR)
    upstream_project = home / "upstream_project"
    _write_settings(upstream_project / _UPSTREAM_DIR)
    return home, project, upstream_project


def _test_env(
    bins: _FakeBins, home: Path, tmp_path: Path, *, with_ccc: bool = True
) -> dict[str, str]:
    """PATH holds the fake `ccd`, optionally the decoy `ccc`, and the system dirs
    minus any that hold a real `ccc` or `ccd`."""
    system = [
        d
        for d in os.environ["PATH"].split(os.pathsep)
        if d and not (Path(d) / "ccc").exists() and not (Path(d) / "ccd").exists()
    ]
    fakes = [str(bins.ccd_dir), *([str(bins.ccc_dir)] if with_ccc else [])]
    env = {
        **os.environ,
        "PATH": os.pathsep.join(fakes + system),
        "HOME": str(home),
        # Upstream's variable points somewhere the fork must not look.
        "COCOINDEX_CODE_DIR": str(tmp_path / "decoy" / _UPSTREAM_DIR),
    }
    env.pop("COCOINDEX_DOC_DIR", None)
    return env


@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="hooks are bash commands"
)
@pytest.mark.parametrize("command", list(_hook_commands().values()), ids=list(_hook_commands()))
def test_hook_indexes_projects_but_not_user_settings_root(command: str, tmp_path: Path) -> None:
    """The hook runs `ccd index` in a dir with ``.cocoindex_doc/settings.yml`` but
    never in the dir holding the user settings dir (``$HOME``, or the parent of a
    ``.cocoindex_doc`` COCOINDEX_DOC_DIR), and never runs upstream's ``ccc`` or
    indexes an upstream-only project.
    """
    bins = _FakeBins(tmp_path)
    home, project, upstream_project = _home_with_stale_project(tmp_path)
    workspace = tmp_path / "workspace"
    _write_settings(workspace / _FORK_DIR)
    upstream_workspace = tmp_path / "upstream_workspace"
    _write_settings(upstream_workspace / _FORK_DIR)
    _write_settings(upstream_workspace / _UPSTREAM_DIR)

    def run(root: Path, with_ccc: bool = True, **extra_env: str) -> None:
        env = {
            **_test_env(bins, home, tmp_path, with_ccc=with_ccc),
            "CLAUDE_PROJECT_DIR": str(root),
            **extra_env,
        }
        subprocess.run(["bash", "-c", command], env=env, check=True, cwd=tmp_path)

    run(home)
    run(workspace, COCOINDEX_DOC_DIR=str(workspace / _FORK_DIR))
    run(upstream_project)
    assert bins.ccd_runs() == []

    # Upstream's variable naming this dir's .cocoindex_code does not make it the
    # user settings root.
    run(upstream_workspace, COCOINDEX_CODE_DIR=str(upstream_workspace / _UPSTREAM_DIR))
    run(project)
    # Only `ccd` installed: the hook still finds it.
    run(project, with_ccc=False)
    assert bins.ccd_runs() == [
        f"{upstream_workspace} index",
        f"{project} index",
        f"{project} index",
    ]
    assert not bins.ccc_log.exists()


def _node_strips_types() -> bool:
    node = shutil.which("node")
    if node is None:
        return False
    probe = subprocess.run(
        [node, "-p", "Boolean(process.features.typescript)"], capture_output=True, text=True
    )
    return probe.stdout.strip() == "true"


_EXTENSION_DRIVER = """
import { pathToFileURL } from "node:url";
const [extension, ...cwds] = process.argv.slice(1);
const { default: cccIndex } = await import(pathToFileURL(extension).href);
const handlers = {};
cccIndex({ on: (event, handler) => { handlers[event] = handler; } });
for (const cwd of cwds) await handlers.session_start({}, { cwd });
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the fake ccd is a shell script")
@pytest.mark.skipif(not _node_strips_types(), reason="needs node with TypeScript type stripping")
def test_omp_extension_indexes_projects_but_not_user_settings_root(tmp_path: Path) -> None:
    """Same contract as the hooks, through the real extension module."""
    bins = _FakeBins(tmp_path)
    home, project, upstream_project = _home_with_stale_project(tmp_path)
    (project / "src").mkdir()
    (upstream_project / "src").mkdir()

    subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            _EXTENSION_DRIVER,
            str(REPO_ROOT / "extensions" / "ccc-index.ts"),
            str(home),
            str(upstream_project / "src"),
            str(project / "src"),
        ],
        env=_test_env(bins, home, tmp_path),
        check=True,
        cwd=tmp_path,
    )

    assert bins.ccd_runs() == [f"{project} index"]
    assert not bins.ccc_log.exists()
