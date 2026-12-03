"""The fork's identity keeps it apart from upstream cocoindex-code.

With upstream's directories, project settings and ``COCOINDEX_CODE_*`` variables
all present, the fork must read only its own (``_identity.py``).
"""

from __future__ import annotations

import ast
import re
import sys
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from cocoindex_code import _identity, client
from cocoindex_code._daemon_paths import (
    daemon_lock_path,
    daemon_pid_path,
    daemon_runtime_dir,
    daemon_socket_path,
)
from cocoindex_code._identity import (
    APP_NAME,
    COMMAND,
    DISPLAY_NAME,
    ENV_DIR,
    ENV_PREFIX,
    ENV_RUNTIME_DIR,
    PIPE_NAME_PREFIX,
    SETTINGS_DIR_NAME,
    SHORT_SOCKET_PREFIX,
    UPSTREAM_SETTINGS_DIR_NAME,
)
from cocoindex_code.settings import (
    DEFAULT_EXCLUDED_PATTERNS,
    _reset_db_path_mapping_cache,
    _reset_host_path_mapping_cache,
    find_legacy_project_root,
    find_parent_with_marker,
    find_project_root,
    format_path_for_display,
    load_project_settings,
    load_user_settings,
    project_settings_path,
    resolve_db_dir,
    user_settings_dir,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC = _REPO_ROOT / "src" / "cocoindex_code"

# Every variable the code reads, by its suffix after the prefix.
_ENV_SUFFIXES = (
    "DIR",
    "RUNTIME_DIR",
    "DB_PATH_MAPPING",
    "HOST_PATH_MAPPING",
    "HOST_CWD",
    "ROOT_PATH",
    "DAEMON_SUPERVISED",
    "EMBEDDING_MODEL",
    "DEVICE",
    "EXCLUDED_PATTERNS",
    "EXTRA_EXTENSIONS",
)
_UPSTREAM_ENV_PREFIX = "COCOINDEX_CODE_"
_UPSTREAM_GITIGNORE = "# CocoIndex Code (ccc)\n/.cocoindex_code/\n"


class _Layout:
    def __init__(self, root: Path) -> None:
        self.home = root / "home"
        self.project = root / "proj"
        self.upstream_only = root / "upstream_only"
        self.decoy = root / "decoy"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture()
def both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Layout]:
    """Upstream's and the fork's directories side by side, upstream env vars set to decoys."""
    lay = _Layout(tmp_path)
    _write(
        lay.home / UPSTREAM_SETTINGS_DIR_NAME / "global_settings.yml",
        "embedding:\n  model: decoy/upstream-model\n  provider: litellm\n",
    )
    _write(
        lay.home / SETTINGS_DIR_NAME / "global_settings.yml",
        "embedding:\n  model: doc/model\n  provider: litellm\n",
    )
    _write(
        lay.project / UPSTREAM_SETTINGS_DIR_NAME / "settings.yml",
        "include_patterns:\n  - '**/*.upstream'\n",
    )
    _write(lay.project / SETTINGS_DIR_NAME / "settings.yml", "include_patterns:\n  - '**/*.doc'\n")
    (lay.project / "src").mkdir()
    _write(
        lay.upstream_only / UPSTREAM_SETTINGS_DIR_NAME / "settings.yml", "include_patterns: []\n"
    )
    _write(lay.upstream_only / UPSTREAM_SETTINGS_DIR_NAME / "cocoindex.db", "x")
    (lay.decoy / "cwd").mkdir(parents=True)

    decoys = {
        "DIR": str(lay.decoy / "dir"),
        "RUNTIME_DIR": str(lay.decoy / "run"),
        "DB_PATH_MAPPING": f"{lay.project}={lay.decoy / 'db'}",
        "HOST_PATH_MAPPING": f"{lay.project}={lay.decoy / 'host'}",
        "HOST_CWD": str(lay.decoy / "cwd"),
        "ROOT_PATH": str(lay.upstream_only),
        "DAEMON_SUPERVISED": "1",
        "EMBEDDING_MODEL": "sbert/decoy-model",
        "DEVICE": "decoy-device",
        "EXCLUDED_PATTERNS": '["**/decoy-excluded"]',
        "EXTRA_EXTENSIONS": "decoyext",
    }
    assert set(decoys) == set(_ENV_SUFFIXES)
    for suffix, value in decoys.items():
        monkeypatch.setenv(_UPSTREAM_ENV_PREFIX + suffix, value)
        monkeypatch.delenv(ENV_PREFIX + suffix, raising=False)
    monkeypatch.setenv("HOME", str(lay.home))
    monkeypatch.setenv("USERPROFILE", str(lay.home))
    _reset_db_path_mapping_cache()
    _reset_host_path_mapping_cache()
    yield lay
    _reset_db_path_mapping_cache()
    _reset_host_path_mapping_cache()


def _assert_fork_socket(path: str, runtime_dir: Path) -> None:
    short_prefix = str(Path(tempfile.gettempdir()) / f"{SHORT_SOCKET_PREFIX}-")
    assert path == str(runtime_dir / "daemon.sock") or path.startswith(short_prefix)
    assert "cocoindex_code" not in path
    assert "ccc-" not in path


def test_identity_names() -> None:
    assert (APP_NAME, COMMAND, SETTINGS_DIR_NAME) == ("cocoindex-doc", "ccd", ".cocoindex_doc")
    assert ENV_PREFIX == "COCOINDEX_DOC_"
    for suffix in _ENV_SUFFIXES:
        assert getattr(_identity, f"ENV_{suffix}") == ENV_PREFIX + suffix
    assert SETTINGS_DIR_NAME != UPSTREAM_SETTINGS_DIR_NAME


def test_fork_reads_only_its_own_dirs(both: _Layout) -> None:
    doc_dir = both.home / SETTINGS_DIR_NAME

    assert user_settings_dir() == doc_dir
    assert load_user_settings().embedding.model == "doc/model"
    assert find_project_root(both.project / "src") == both.project.resolve()
    assert project_settings_path(both.project) == both.project / SETTINGS_DIR_NAME / "settings.yml"
    assert load_project_settings(both.project).include_patterns == ["**/*.doc"]
    assert resolve_db_dir(both.project) == both.project / SETTINGS_DIR_NAME
    assert format_path_for_display(both.project) == str(both.project)

    assert daemon_runtime_dir() == doc_dir
    assert daemon_lock_path() == doc_dir / "daemon.lock"
    assert daemon_pid_path() == doc_dir / "daemon.pid"
    _assert_fork_socket(daemon_socket_path(), doc_dir)

    assert client._is_daemon_supervised() is False


def test_upstream_only_project_is_not_a_project(both: _Layout) -> None:
    assert find_project_root(both.upstream_only) is None
    assert find_legacy_project_root(both.upstream_only) is None
    assert find_parent_with_marker(both.upstream_only / "sub") is None


def test_legacy_entry_ignores_upstream_env(
    both: _Layout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cocoindex_code.protocol import IndexResponse
    from cocoindex_code.server import main

    (both.home / SETTINGS_DIR_NAME / "global_settings.yml").unlink()
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    monkeypatch.chdir(fresh)
    monkeypatch.setattr("sys.argv", [APP_NAME, "index"])
    indexed: list[str] = []

    def _index(root: str, **_kwargs: object) -> IndexResponse:
        indexed.append(root)
        return IndexResponse(success=False, message="stub")

    monkeypatch.setattr("cocoindex_code.client.index", _index)

    main()

    assert indexed == [str(fresh.resolve())]
    user = load_user_settings()
    assert user.embedding.model != "decoy-model"
    assert user.embedding.device != "decoy-device"
    project = load_project_settings(fresh)
    assert "**/decoy-excluded" not in project.exclude_patterns
    assert "**/*.decoyext" not in project.include_patterns
    assert not (both.upstream_only / SETTINGS_DIR_NAME).exists()


def test_init_beside_upstream_settings(both: _Layout, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from cocoindex_code import cli

    repo = both.project.parent / "repo"
    (repo / ".git").mkdir(parents=True)
    upstream_settings = repo / UPSTREAM_SETTINGS_DIR_NAME / "settings.yml"
    _write(upstream_settings, "include_patterns:\n  - '**/*.upstream'\n")
    _write(repo / ".gitignore", _UPSTREAM_GITIGNORE)
    monkeypatch.chdir(repo)

    result = CliRunner().invoke(cli.app, ["init"])

    assert result.exit_code == 0, result.output
    assert f"`{COMMAND} index`" in result.output
    assert Path.cwd() == repo  # the upstream HOST_CWD decoy was not followed
    assert (repo / SETTINGS_DIR_NAME / "settings.yml").is_file()
    assert upstream_settings.read_text() == "include_patterns:\n  - '**/*.upstream'\n"
    gitignore = (repo / ".gitignore").read_text()
    assert gitignore.startswith(_UPSTREAM_GITIGNORE)
    assert f"# {DISPLAY_NAME} ({COMMAND})\n/{SETTINGS_DIR_NAME}/\n" in gitignore

    cli.remove_from_gitignore(repo)
    assert (repo / ".gitignore").read_text() == _UPSTREAM_GITIGNORE


def test_daemon_addresses_never_upstream(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    long_dir = tmp_path / ("x" * 120)
    monkeypatch.setenv(ENV_RUNTIME_DIR, str(long_dir))

    short = daemon_socket_path()
    assert short.startswith(str(Path(tempfile.gettempdir()) / f"{SHORT_SOCKET_PREFIX}-"))
    _assert_fork_socket(short, long_dir)

    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "win32")
        pipe = daemon_socket_path()
    assert pipe.startswith(rf"\\.\pipe\{PIPE_NAME_PREFIX}_")
    assert "cocoindex_code" not in pipe


def test_new_env_names_are_honored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_DIR, str(tmp_path / "data"))
    monkeypatch.setenv(ENV_RUNTIME_DIR, str(tmp_path / "run"))
    assert user_settings_dir() == tmp_path / "data"
    assert daemon_runtime_dir() == tmp_path / "run"


def test_console_scripts() -> None:
    with open(_REPO_ROOT / "pyproject.toml", "rb") as f:
        project = tomllib.load(f)["project"]
    assert project["name"] == APP_NAME
    assert project["scripts"] == {COMMAND: "cocoindex_code.cli:app"}


def test_find_ccc_executable_finds_only_fork_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setattr(sys, "executable", str(bin_dir / "python"))
    (bin_dir / "ccc").write_text("")
    assert client._find_ccc_executable() is None

    (bin_dir / COMMAND).write_text("")
    assert client._find_ccc_executable() == str(bin_dir / COMMAND)


def test_default_excludes_cover_both_settings_dirs() -> None:
    assert f"**/{SETTINGS_DIR_NAME}" in DEFAULT_EXCLUDED_PATTERNS
    assert f"**/{UPSTREAM_SETTINGS_DIR_NAME}" in DEFAULT_EXCLUDED_PATTERNS


# Upstream names in code. The upstream repo URL is allowed.
_UPSTREAM_NAME = re.compile(
    r"COCOINDEX_CODE_|\.cocoindex_code|\bccc\b|(?<!cocoindex-io/)cocoindex-code"
)


def _code_strings(tree: ast.AST) -> Iterator[ast.Constant]:
    """String constants in *tree*, skipping docstrings and other bare string statements."""
    bare = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in bare:
            yield node


def test_no_upstream_names_in_src() -> None:
    hits = []
    for path in sorted(_SRC.glob("*.py")):
        if path.name in ("_identity.py", "_version.py"):
            continue
        for node in _code_strings(ast.parse(path.read_text(), filename=str(path))):
            assert isinstance(node.value, str)
            if _UPSTREAM_NAME.search(node.value):
                hits.append(f"{path.name}:{node.lineno}: {node.value!r}")
    assert hits == []
