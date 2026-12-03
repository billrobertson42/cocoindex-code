"""The names this fork goes by: distribution, command, directories, env vars.

Added in this fork. Every user-visible name that sets the fork apart from
upstream cocoindex-code is defined here and read from here, so a rename is a
change to this module only. The import package stays ``cocoindex_code`` to keep
the diff against upstream small.

Stdlib only: it must not import anything from the package.
"""

from __future__ import annotations

_SLUG = "cocoindex_doc"

COMMAND = "ccd"
"""The console script name."""

APP_NAME = _SLUG.replace("_", "-")
"""The distribution name, also the MCP server name and the name in messages."""

DISPLAY_NAME = "CocoIndex Doc"


def install_with_extra_hint(extra: str) -> str:
    """How to install this fork with an optional extra.

    The fork is not published on PyPI, so the hint installs from the local
    checkout; ``pip install APP_NAME[extra]`` would fail or fetch a third party's
    package.
    """
    return f"`uv tool install --force --editable '.[{extra}]'` from the {APP_NAME} checkout"


ISSUES_URL = "https://github.com/billrobertson42/cocoindex-code/issues"
"""Where users report bugs. Keep in step with [project.urls] in pyproject.toml."""

SETTINGS_DIR_NAME = f".{_SLUG}"
"""The user data dir under ``$HOME`` and the per-project settings dir."""

ENV_PREFIX = _SLUG.upper() + "_"

PIPE_NAME_PREFIX = _SLUG
"""Windows named pipe prefix for the daemon address."""

SHORT_SOCKET_PREFIX = COMMAND
"""Prefix of the short fallback Unix socket in the temp dir."""

UPSTREAM_SETTINGS_DIR_NAME = ".cocoindex_code"
"""Upstream's settings dir. Used only to keep it out of the index."""

ENV_DIR = f"{ENV_PREFIX}DIR"
ENV_RUNTIME_DIR = f"{ENV_PREFIX}RUNTIME_DIR"
ENV_DB_PATH_MAPPING = f"{ENV_PREFIX}DB_PATH_MAPPING"
ENV_HOST_PATH_MAPPING = f"{ENV_PREFIX}HOST_PATH_MAPPING"
ENV_HOST_CWD = f"{ENV_PREFIX}HOST_CWD"
ENV_ROOT_PATH = f"{ENV_PREFIX}ROOT_PATH"
ENV_DAEMON_SUPERVISED = f"{ENV_PREFIX}DAEMON_SUPERVISED"
ENV_EMBEDDING_MODEL = f"{ENV_PREFIX}EMBEDDING_MODEL"
ENV_DEVICE = f"{ENV_PREFIX}DEVICE"
ENV_EXCLUDED_PATTERNS = f"{ENV_PREFIX}EXCLUDED_PATTERNS"
ENV_EXTRA_EXTENSIONS = f"{ENV_PREFIX}EXTRA_EXTENSIONS"
