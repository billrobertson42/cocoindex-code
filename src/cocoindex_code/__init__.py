"""CocoIndex Code - MCP server for indexing and querying codebases."""

# Modified in this fork: names come from _identity.py.

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from ._identity import APP_NAME

# Identify this application in cocoindex's telemetry payloads. Must be set
# before any `import cocoindex` runs (the value is read once at telemetry
# init time). See cocoindex-io/cocoindex#1992.
os.environ.setdefault("COCOINDEX_APPLICATION_FOR_TRACKING", APP_NAME)
# This fork is all local: cocoindex's usage tracking is always off, whatever
# the caller's environment says. Same timing constraint as above.
os.environ["COCOINDEX_DISABLE_USAGE_TRACKING"] = "1"

from ._version import __version__  # noqa: E402

if TYPE_CHECKING:
    from .server import main as main

__all__ = ["main", "__version__"]


def __getattr__(name: str) -> Any:
    if name == "main":
        from .server import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
