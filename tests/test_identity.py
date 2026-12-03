"""The fork's identity keeps it apart from upstream cocoindex-code.

With upstream's directories, project settings and ``COCOINDEX_CODE_*`` variables
all present, the fork must read only its own (``_identity.py``).

Upstream's names are written here as literals, never read from ``_identity``,
so a change to the constant under test cannot also change what the test expects.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Iterator
from datetime import timedelta
from multiprocessing.connection import Client
from pathlib import Path
from typing import Any

import pytest
import yaml
from conftest import StubEmbedder

from cocoindex_code import _identity, client
from cocoindex_code._daemon_paths import (
    connection_family,
    daemon_lock_path,
    daemon_pid_path,
    daemon_runtime_dir,
    daemon_socket_path,
    read_last_exit_marker,
)
from cocoindex_code._identity import (
    APP_NAME,
    COMMAND,
    DISPLAY_NAME,
    ENV_PREFIX,
    ENV_RUNTIME_DIR,
    ISSUES_URL,
    PIPE_NAME_PREFIX,
    SETTINGS_DIR_NAME,
    SHORT_SOCKET_PREFIX,
    UPSTREAM_SETTINGS_DIR_NAME,
)
from cocoindex_code.settings import (
    DEFAULT_EXCLUDED_PATTERNS,
    DEFAULT_ST_MODEL,
    ProjectSettings,
    _reset_db_path_mapping_cache,
    _reset_host_path_mapping_cache,
    default_project_settings,
    find_legacy_project_root,
    find_parent_with_marker,
    find_project_root,
    format_path_for_display,
    load_project_settings,
    load_user_settings,
    project_settings_path,
    resolve_db_dir,
    save_project_settings,
    user_settings_dir,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC = _REPO_ROOT / "src" / "cocoindex_code"

_UPSTREAM_DIR = ".cocoindex_code"
_FORK_DIR = ".cocoindex_doc"
_FORK_URL = "https://github.com/billrobertson42/cocoindex-code"
_UPSTREAM_URL = "https://github.com/cocoindex-io/cocoindex-code"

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
_FORK_ENV_PREFIX = "COCOINDEX_DOC_"
_UPSTREAM_GITIGNORE = f"# CocoIndex Code (ccc)\n/{_UPSTREAM_DIR}/\n"


class _Layout:
    def __init__(self, root: Path) -> None:
        self.home = root / "home"
        self.project = root / "proj"
        self.upstream_only = root / "upstream_only"
        self.decoy = root / "decoy"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _snapshot(directory: Path) -> dict[str, bytes]:
    """Every file under *directory* by relative path, with its bytes."""
    return {
        p.relative_to(directory).as_posix(): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


@pytest.fixture()
def both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Layout]:
    """Upstream's and the fork's directories side by side, upstream env vars set to decoys."""
    lay = _Layout(tmp_path)
    _write(
        lay.home / _UPSTREAM_DIR / "global_settings.yml",
        "embedding:\n  model: decoy/upstream-model\n  provider: litellm\n",
    )
    _write(
        lay.home / _FORK_DIR / "global_settings.yml",
        "embedding:\n  model: doc/model\n  provider: litellm\n",
    )
    _write(
        lay.project / _UPSTREAM_DIR / "settings.yml",
        "include_patterns:\n  - '**/*.upstream'\n",
    )
    _write(lay.project / _FORK_DIR / "settings.yml", "include_patterns:\n  - '**/*.doc'\n")
    (lay.project / "src").mkdir()
    _write(lay.upstream_only / _UPSTREAM_DIR / "settings.yml", "include_patterns: []\n")
    _write(lay.upstream_only / _UPSTREAM_DIR / "cocoindex.db", "x")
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
        monkeypatch.delenv(_FORK_ENV_PREFIX + suffix, raising=False)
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


def _assert_daemon_paths_under(doc_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The user settings dir and every daemon path resolve to *doc_dir*."""
    assert user_settings_dir() == doc_dir
    assert daemon_runtime_dir() == doc_dir
    assert daemon_lock_path() == doc_dir / "daemon.lock"
    assert daemon_pid_path() == doc_dir / "daemon.pid"
    with monkeypatch.context() as m:
        m.setenv(ENV_RUNTIME_DIR, str(doc_dir))
        expected_socket = daemon_socket_path()
    assert daemon_socket_path() == expected_socket
    _assert_fork_socket(expected_socket, doc_dir)


def test_identity_names() -> None:
    assert (APP_NAME, COMMAND, SETTINGS_DIR_NAME) == ("cocoindex-doc", "ccd", _FORK_DIR)
    assert ENV_PREFIX == _FORK_ENV_PREFIX
    for suffix in _ENV_SUFFIXES:
        assert getattr(_identity, f"ENV_{suffix}") == _FORK_ENV_PREFIX + suffix
    assert UPSTREAM_SETTINGS_DIR_NAME == _UPSTREAM_DIR
    assert ISSUES_URL == f"{_FORK_URL}/issues"
    with open(_REPO_ROOT / "pyproject.toml", "rb") as f:
        urls = tomllib.load(f)["project"]["urls"]
    assert urls["Issues"] == ISSUES_URL


def test_telemetry_application_name() -> None:
    """Importing the package names the fork in cocoindex's telemetry."""
    env = {k: v for k, v in os.environ.items() if k != "COCOINDEX_APPLICATION_FOR_TRACKING"}
    env["COCOINDEX_DISABLE_USAGE_TRACKING"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, cocoindex_code; print(os.environ['COCOINDEX_APPLICATION_FOR_TRACKING'])",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "cocoindex-doc"


@pytest.mark.parametrize("caller_value", [None, "0", ""])
def test_import_forces_usage_tracking_off(caller_value: str | None) -> None:
    """Importing the package turns cocoindex's usage tracking off, overriding the caller.

    The package does not import cocoindex at import time, so the subprocess
    sends nothing even when the guard is missing.
    """
    env = {k: v for k, v in os.environ.items() if k != "COCOINDEX_DISABLE_USAGE_TRACKING"}
    if caller_value is not None:
        env["COCOINDEX_DISABLE_USAGE_TRACKING"] = caller_value
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sys, cocoindex_code\n"
            "assert 'cocoindex' not in sys.modules\n"
            "print(os.environ.get('COCOINDEX_DISABLE_USAGE_TRACKING'))",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "1"


def test_dockerfile_runtime_env_is_local_only() -> None:
    """The image's runtime ENV turns off usage tracking and Hub downloads.

    HF_HUB_OFFLINE must come after the step that bakes the model in, or the
    bake itself could not download it.
    """
    text = (_REPO_ROOT / "docker" / "Dockerfile").read_text()
    runtime_env = text.index("ENV COCOINDEX_DOC_DIR=")
    block = text[runtime_env : text.index("\n\n", runtime_env)]
    assert "COCOINDEX_DISABLE_USAGE_TRACKING=1" in block
    assert "HF_HUB_OFFLINE=1" in block
    assert text.index("SentenceTransformer(") < runtime_env


def test_fork_reads_only_its_own_dirs(both: _Layout) -> None:
    doc_dir = both.home / _FORK_DIR

    assert user_settings_dir() == doc_dir
    assert load_user_settings().embedding.model == "doc/model"
    assert find_project_root(both.project / "src") == both.project.resolve()
    assert project_settings_path(both.project) == both.project / _FORK_DIR / "settings.yml"
    assert load_project_settings(both.project).include_patterns == ["**/*.doc"]
    assert resolve_db_dir(both.project) == both.project / _FORK_DIR
    assert format_path_for_display(both.project) == str(both.project)

    assert daemon_runtime_dir() == doc_dir
    assert daemon_lock_path() == doc_dir / "daemon.lock"
    assert daemon_pid_path() == doc_dir / "daemon.pid"
    _assert_fork_socket(daemon_socket_path(), doc_dir)

    assert client._is_daemon_supervised() is False


def test_paths_never_fall_back_to_upstream_home(
    both: _Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no fork dir yet and upstream's ``~/.cocoindex_code`` present, every
    path still points at ``~/.cocoindex_doc``."""
    shutil.rmtree(both.home / _FORK_DIR)
    assert (both.home / _UPSTREAM_DIR).is_dir()

    _assert_daemon_paths_under(both.home / _FORK_DIR, monkeypatch)


def test_upstream_only_project_is_not_a_project(both: _Layout) -> None:
    assert find_project_root(both.upstream_only) is None
    assert find_legacy_project_root(both.upstream_only) is None
    assert find_parent_with_marker(both.upstream_only / "sub") is None


def test_upstream_only_project_has_no_settings(both: _Layout) -> None:
    with pytest.raises(FileNotFoundError):
        load_project_settings(both.upstream_only)


def test_legacy_entry_ignores_upstream_env(
    both: _Layout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cocoindex_code.protocol import IndexResponse
    from cocoindex_code.server import main

    shutil.rmtree(both.home / _FORK_DIR)
    upstream_home = _snapshot(both.home / _UPSTREAM_DIR)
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
    assert (both.home / _FORK_DIR / "global_settings.yml").is_file()
    user = load_user_settings()
    assert user.embedding.model == DEFAULT_ST_MODEL
    assert "decoy" not in user.embedding.model
    assert "decoy" not in str(user.embedding.device)
    project = load_project_settings(fresh)
    assert "**/decoy-excluded" not in project.exclude_patterns
    assert "**/*.decoyext" not in project.include_patterns
    assert not (both.upstream_only / _FORK_DIR).exists()
    assert _snapshot(both.home / _UPSTREAM_DIR) == upstream_home
    _assert_daemon_paths_under(both.home / _FORK_DIR, monkeypatch)


def test_init_beside_upstream_settings(both: _Layout, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from cocoindex_code import cli

    repo = both.project.parent / "repo"
    (repo / ".git").mkdir(parents=True)
    upstream_settings = repo / _UPSTREAM_DIR / "settings.yml"
    _write(upstream_settings, "include_patterns:\n  - '**/*.upstream'\n")
    _write(repo / ".gitignore", _UPSTREAM_GITIGNORE)
    monkeypatch.chdir(repo)

    result = CliRunner().invoke(cli.app, ["init"])

    assert result.exit_code == 0, result.output
    assert f"`{COMMAND} index`" in result.output
    assert Path.cwd() == repo  # the upstream HOST_CWD decoy was not followed
    assert (repo / _FORK_DIR / "settings.yml").is_file()
    assert upstream_settings.read_text() == "include_patterns:\n  - '**/*.upstream'\n"
    gitignore = (repo / ".gitignore").read_text()
    assert gitignore.startswith(_UPSTREAM_GITIGNORE)
    assert f"# {DISPLAY_NAME} ({COMMAND})\n/{_FORK_DIR}/\n" in gitignore

    cli.remove_from_gitignore(repo)
    assert (repo / ".gitignore").read_text() == _UPSTREAM_GITIGNORE


@pytest.mark.parametrize("upstream_files", [True, False], ids=["files", "empty"])
def test_reset_all_leaves_upstream_dir_untouched(
    both: _Layout, monkeypatch: pytest.MonkeyPatch, upstream_files: bool
) -> None:
    from typer.testing import CliRunner

    from cocoindex_code import cli

    if upstream_files:
        _write(both.project / _UPSTREAM_DIR / "cocoindex.db", "upstream state")
        _write(both.project / _UPSTREAM_DIR / "target_sqlite.db", "upstream index")
    else:
        shutil.rmtree(both.project / _UPSTREAM_DIR)
        (both.project / _UPSTREAM_DIR).mkdir()
    _write(both.project / _FORK_DIR / "cocoindex.db", "fork state")
    upstream = _snapshot(both.project / _UPSTREAM_DIR)
    monkeypatch.chdir(both.project)
    removed: list[str] = []
    monkeypatch.setattr(client, "remove_project", removed.append)

    result = CliRunner().invoke(cli.app, ["reset", "--all", "-f"])

    assert result.exit_code == 0, result.output
    assert removed == [str(both.project.resolve())]
    assert not (both.project / _FORK_DIR).exists()
    assert (both.project / _UPSTREAM_DIR).is_dir()
    assert _snapshot(both.project / _UPSTREAM_DIR) == upstream


@pytest.mark.parametrize("upstream_present", [True, False], ids=["present", "absent"])
async def test_index_run_leaves_upstream_dir_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_embedder: StubEmbedder,
    upstream_present: bool,
) -> None:
    from cocoindex.connectors import sqlite as coco_sqlite

    from cocoindex_code.project import Project

    for suffix in _ENV_SUFFIXES:
        monkeypatch.delenv(_FORK_ENV_PREFIX + suffix, raising=False)
    monkeypatch.setenv(_UPSTREAM_ENV_PREFIX + "DB_PATH_MAPPING", f"{tmp_path}={tmp_path / 'decoy'}")
    _reset_db_path_mapping_cache()
    project_root = tmp_path / "proj"
    _write(project_root / "main.py", "def main() -> None:\n    pass\n")
    upstream_dir = project_root / _UPSTREAM_DIR
    if upstream_present:
        _write(upstream_dir / "settings.yml", "include_patterns:\n  - '**/*.py'\n")
        _write(upstream_dir / "cocoindex.db", "upstream state")
        _write(upstream_dir / "x.py", "def upstream() -> None:\n    pass\n")
        _write(project_root / "sub" / _UPSTREAM_DIR / "y.py", "def nested() -> None:\n    pass\n")
    before = _snapshot(upstream_dir) if upstream_present else None
    save_project_settings(project_root, _settings_indexing_hidden_dirs())

    project = await Project.create(project_root, stub_embedder, indexing_params={}, query_params={})
    try:
        await project.run_index()
    finally:
        project.close()
    _reset_db_path_mapping_cache()

    if upstream_present:
        assert _snapshot(upstream_dir) == before
    else:
        assert not upstream_dir.exists()
    assert not (tmp_path / "decoy").exists()
    fork_dir = project_root / _FORK_DIR
    assert (fork_dir / "cocoindex.db").exists()
    assert (fork_dir / "target_sqlite.db").exists()
    conn = coco_sqlite.connect(str(fork_dir / "target_sqlite.db"), load_vec=True)
    try:
        with conn.readonly() as db:
            paths = {row[0] for row in db.execute("SELECT file_path FROM code_chunks_vec")}
    finally:
        conn.close()
    assert paths == {"main.py"}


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


def _start_daemon_thread(
    *, idle_timeout_s: float, idle_check_interval_s: float
) -> threading.Thread:
    """Run the daemon in-process and wait for its socket to appear."""
    import cocoindex_code.daemon as dm

    thread = threading.Thread(
        target=lambda: dm.run_daemon(
            idle_timeout=timedelta(seconds=idle_timeout_s),
            idle_check_interval=timedelta(seconds=idle_check_interval_s),
        ),
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if os.path.exists(daemon_socket_path()):
            return thread
        if not thread.is_alive():
            raise RuntimeError("Daemon thread exited before its socket appeared")
        time.sleep(0.05)
    raise TimeoutError("In-process daemon did not start")


def _stop_daemon_thread(thread: threading.Thread) -> None:
    from cocoindex_code._version import __version__
    from cocoindex_code.protocol import HandshakeRequest, StopRequest, encode_request

    if not thread.is_alive():
        return
    try:
        conn = Client(daemon_socket_path(), family=connection_family())
        conn.send_bytes(encode_request(HandshakeRequest(version=__version__)))
        conn.recv_bytes()
        conn.send_bytes(encode_request(StopRequest()))
        conn.recv_bytes()
        conn.close()
    except Exception:
        pass
    thread.join(timeout=10)


@pytest.mark.parametrize(
    "prefix", [_UPSTREAM_ENV_PREFIX, _FORK_ENV_PREFIX], ids=["upstream", "fork"]
)
def test_daemon_ignores_upstream_supervised_flag(
    prefix: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the fork's variable makes the daemon supervised: under upstream's it
    still idle-exits, as an unsupervised daemon does."""
    import cocoindex_code.daemon as dm

    base_dir = Path(tempfile.mkdtemp(prefix="ccd_id_"))
    for suffix in _ENV_SUFFIXES:
        monkeypatch.delenv(_FORK_ENV_PREFIX + suffix, raising=False)
    monkeypatch.setenv(_FORK_ENV_PREFIX + "DIR", str(base_dir))
    monkeypatch.setenv(_UPSTREAM_ENV_PREFIX + "RUNTIME_DIR", str(tmp_path / "decoy-run"))
    monkeypatch.setenv(prefix + "DAEMON_SUPERVISED", "1")

    recorded: list[bool] = []

    real_reaper = dm.IdleReaper

    def _recording_reaper(timeout: timedelta, *, supervised: bool) -> Any:
        recorded.append(supervised)
        return real_reaper(timeout, supervised=supervised)

    monkeypatch.setattr(dm, "IdleReaper", _recording_reaper)

    try:
        thread = _start_daemon_thread(idle_timeout_s=1.0, idle_check_interval_s=0.2)
        try:
            if prefix == _UPSTREAM_ENV_PREFIX:
                thread.join(timeout=15)
                assert not thread.is_alive(), "daemon did not idle-exit"
                assert recorded == [False]
                marker = read_last_exit_marker()
                assert marker is not None
                assert marker.reason == "idle_timeout"
            else:
                # The socket is bound before IdleReaper is built, so wait for it.
                deadline = time.monotonic() + 15
                while not recorded and time.monotonic() < deadline:
                    time.sleep(0.05)
                assert recorded == [True]
                time.sleep(1.5)
                assert thread.is_alive(), "supervised daemon idle-exited"
        finally:
            _stop_daemon_thread(thread)
        assert not thread.is_alive()
        assert not (tmp_path / "decoy-run").exists()
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


def test_console_scripts() -> None:
    with open(_REPO_ROOT / "pyproject.toml", "rb") as f:
        project = tomllib.load(f)["project"]
    assert project["name"] == "cocoindex-doc"
    assert project["scripts"] == {"ccd": "cocoindex_code.cli:app"}


def test_find_ccc_executable_finds_only_fork_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setattr(sys, "executable", str(bin_dir / "python"))
    (bin_dir / "ccc").write_text("")
    assert client._find_ccc_executable() is None

    (bin_dir / "ccd").write_text("")
    assert client._find_ccc_executable() == str(bin_dir / "ccd")


def test_find_ccc_executable_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setattr(sys, "executable", str(bin_dir / "python.exe"))
    monkeypatch.setattr(sys, "platform", "win32")
    (bin_dir / "ccc.exe").write_text("")
    (bin_dir / "ccc").write_text("")
    assert client._find_ccc_executable() is None

    (bin_dir / "ccd.exe").write_text("")
    assert client._find_ccc_executable() == str(bin_dir / "ccd.exe")


def test_default_excludes_cover_both_settings_dirs() -> None:
    assert f"**/{_FORK_DIR}" in DEFAULT_EXCLUDED_PATTERNS
    assert f"**/{_UPSTREAM_DIR}" in DEFAULT_EXCLUDED_PATTERNS


def _settings_indexing_hidden_dirs() -> ProjectSettings:
    """Default project settings minus the hidden-directory exclude, as a user who
    wants ``.github`` indexed would set them. The settings-dir excludes must still
    keep both settings trees out."""
    ps = default_project_settings()
    ps.exclude_patterns.remove("**/.*")
    return ps


def test_walk_skips_upstream_settings_tree(tmp_path: Path) -> None:
    from cocoindex_code.file_walk import build_matcher, iter_included_files

    _write(tmp_path / "a.py", "a = 1\n")
    _write(tmp_path / ".github" / "w.py", "w = 1\n")
    _write(tmp_path / _UPSTREAM_DIR / "x.py", "x = 1\n")
    _write(tmp_path / "sub" / _UPSTREAM_DIR / "y.py", "y = 1\n")
    _write(tmp_path / _FORK_DIR / "z.py", "z = 1\n")

    def walk(ps: ProjectSettings) -> set[str]:
        matcher = build_matcher(tmp_path, ps.include_patterns, ps.exclude_patterns)
        return {rel.as_posix() for _, rel in iter_included_files(tmp_path, tmp_path, matcher)}

    assert walk(default_project_settings()) == {"a.py"}
    assert walk(_settings_indexing_hidden_dirs()) == {"a.py", ".github/w.py"}


# Upstream names in code. The upstream repo URL is allowed.
_UPSTREAM_NAME = re.compile(
    r"COCOINDEX_CODE_|\.cocoindex_code|\bccc\b|(?<!cocoindex-io/)cocoindex-code"
)

# Upstream names in shipped non-Python files. Only the fork's own repo URL may
# contain "cocoindex-code"; "ccc" may appear only inside a longer name such as
# the /ccc-src build-context path or the ccc-index.ts file name.
_SHIPPED_UPSTREAM_NAME = re.compile(
    r"COCOINDEX_CODE|cocoindex_code|(?<!billrobertson42/)cocoindex-code|cocoindex-io"
    r"|@?cocoindex\.io|(?<![\w./-])ccc(?![\w.-])"
)

_SHIPPED_FILES = (
    "hooks/hooks.json",
    ".mcp.json",
    "server.json",
    "package.json",
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    ".omp-plugin/plugin.json",
    ".omp-plugin/marketplace.json",
    "extensions/ccc-index.ts",
    "docker/Dockerfile",
    "docker/entrypoint.sh",
    "docker/docker-compose.yml",
)

# The bundled agent skill: every file under skills/, whatever its name.
_SKILL_FILES = tuple(
    p.relative_to(_REPO_ROOT).as_posix() for p in sorted((_REPO_ROOT / "skills").rglob("*.md"))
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


def test_no_upstream_names_in_shipped_files() -> None:
    assert "skills/ccd/SKILL.md" in _SKILL_FILES
    assert len(_SKILL_FILES) >= 3
    hits = []
    for rel in _SHIPPED_FILES + _SKILL_FILES:
        path = _REPO_ROOT / rel
        assert path.is_file(), f"{rel} is missing"
        for lineno, line in enumerate(path.read_text().splitlines(), start=1):
            if _SHIPPED_UPSTREAM_NAME.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()}")
    assert hits == []


def test_project_urls_point_at_fork() -> None:
    with open(_REPO_ROOT / "pyproject.toml", "rb") as f:
        urls: dict[str, Any] = dict(tomllib.load(f)["project"]["urls"])
    assert urls.pop("Upstream") == _UPSTREAM_URL
    assert urls
    for key, url in urls.items():
        assert url.startswith(_FORK_URL), key
        assert not _SHIPPED_UPSTREAM_NAME.search(url), key


def test_compose_stack_does_not_share_upstream_volume() -> None:
    """Upstream's compose file also sits in a ``docker/`` dir, so the default
    project name and its ``cocoindex-data`` volume would resolve to the same
    ``docker_cocoindex-data`` volume, and both daemons would open one index."""
    compose = yaml.safe_load((_REPO_ROOT / "docker" / "docker-compose.yml").read_text())
    assert compose["name"] == "cocoindex-doc"
    assert set(compose["volumes"]) == {"cocoindex-doc-data"}
    service = compose["services"]["cocoindex-doc"]
    assert "cocoindex-doc-data:/var/cocoindex" in service["volumes"]


def test_skill_is_named_for_the_fork() -> None:
    """The bundled skill's name is the fork's command, so it neither runs nor
    shadows upstream's ``ccc`` skill."""
    assert not (_REPO_ROOT / "skills" / "ccc").exists()
    text = (_REPO_ROOT / "skills" / "ccd" / "SKILL.md").read_text()
    assert re.search(r"^name: ccd$", text, re.MULTILINE)


def test_mcp_registry_marker_matches_server_json() -> None:
    server = json.loads((_REPO_ROOT / "server.json").read_text())
    assert server["name"] == "io.github.billrobertson42/cocoindex-doc"
    readme = (_REPO_ROOT / "README.md").read_text()
    assert re.findall(r"mcp-name: (\S+)", readme) == [server["name"]]


def test_release_publish_jobs_run_only_upstream() -> None:
    """The fork publishes nothing: every release job that pushes to PyPI, the
    MCP registry or a container registry is gated to upstream's repository."""
    with open(_REPO_ROOT / ".github" / "workflows" / "release.yml") as f:
        jobs = yaml.safe_load(f)["jobs"]
    publish = [name for name in jobs if name.startswith("publish-")]
    assert sorted(publish) == [
        "publish-docker",
        "publish-to-mcp-registry",
        "publish-to-pypi",
        "publish-to-testpypi",
    ]
    for name in publish:
        assert "github.repository == 'cocoindex-io/cocoindex-code'" in jobs[name]["if"], name
    assert jobs["github-release"]["needs"] == ["publish-to-pypi"]
