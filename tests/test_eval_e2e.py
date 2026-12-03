"""End-to-end tests for `ccc eval` over the e2e fixture corpus (CLI → daemon → index)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from test_e2e import (  # noqa: F401  (e2e_project is a fixture)
    SAMPLE_APP_JS,
    SAMPLE_MAIN_PY,
    e2e_project,
    runner,
)

from cocoindex_code._identity import SETTINGS_DIR_NAME
from cocoindex_code.cli import app

EVAL_QUERIES_YML = """\
- query: calculate fibonacci number
  expect: main.py
- query: database connection
  expect: [./lib/database.py, utils.py]
  lang: python
- query: parse a csv line
  expect: utils.py
  path: 'lib/*'
- query: calculate fibonacci number
  expect: main.py
  lang: javascript
"""


def _write_queries(project: Path, name: str, text: str) -> Path:
    # Outside the project so the query file itself is not indexed.
    queries_file = project.parent / name
    queries_file.write_text(text)
    return queries_file


def test_session_eval(e2e_project: Path) -> None:  # noqa: F811
    """Init → index → eval scores saved queries; --min-recall gates the exit code."""
    runner.invoke(app, ["init"], catch_exceptions=False)
    result = runner.invoke(app, ["index"], catch_exceptions=False)
    assert result.exit_code == 0, result.output

    queries_file = _write_queries(e2e_project, "queries.yml", EVAL_QUERIES_YML)

    result = runner.invoke(app, ["eval", str(queries_file), "--json"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    fib, db, csv, fib_js = payload["queries"]
    assert fib["expect"] == ["main.py"]
    assert fib["rank"] is not None and fib["rank"] <= 3
    assert fib["matched_file"] == "main.py"
    assert db["expect"] == ["lib/database.py", "utils.py"]
    assert db["rank"] is not None and db["rank"] <= 3
    # The path filter excludes utils.py, so this query is a guaranteed miss.
    assert csv["rank"] is None and csv["matched_file"] is None
    # The language filter excludes main.py (the corpus has no JavaScript), so a miss.
    assert fib_js["rank"] is None and fib_js["matched_file"] is None
    summary = payload["summary"]
    assert summary["total"] == 4
    assert summary["recall_at_10"] == pytest.approx(0.5)
    assert 0 < summary["mrr"] <= 0.5

    # Text output: per-query rows and a summary line.
    result = runner.invoke(app, ["eval", str(queries_file)], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert "miss  parse a csv line" in result.output
    assert "recall@10: 0.500" in result.output

    # Scores do not depend on the working directory.
    os.chdir(e2e_project / "lib")
    result = runner.invoke(app, ["eval", str(queries_file), "--json"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["queries"][0]["rank"] == fib["rank"]
    os.chdir(e2e_project)

    result = runner.invoke(
        app, ["eval", str(queries_file), "--min-recall", "0.5"], catch_exceptions=False
    )
    assert result.exit_code == 0, result.output
    result = runner.invoke(
        app, ["eval", str(queries_file), "--min-recall", "1.0"], catch_exceptions=False
    )
    assert result.exit_code == 1
    assert "below --min-recall" in result.output

    # Bad option values are usage errors.
    for args in (["--min-recall", "nan"], ["--limit", "9"]):
        result = runner.invoke(app, ["eval", str(queries_file), *args], catch_exceptions=False)
        assert result.exit_code == 2, (args, result.output)

    # An invalid query file fails before any search.
    bad_file = _write_queries(e2e_project, "bad.yml", "- query: q\n")
    result = runner.invoke(app, ["eval", str(bad_file)], catch_exceptions=False)
    assert result.exit_code == 1
    assert "missing `expect`" in result.output


def test_session_eval_limit(e2e_project: Path) -> None:  # noqa: F811
    """--limit sets how deep each query looks: a hit past rank 10 needs a larger limit."""
    # Twelve copies of main.py each rank level with main.py for a fibonacci query,
    # pushing utils.py past rank 10.
    for i in range(12):
        (e2e_project / f"fib_copy_{i:02d}.py").write_text(SAMPLE_MAIN_PY)
    runner.invoke(app, ["init"], catch_exceptions=False)
    result = runner.invoke(app, ["index"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    queries_file = _write_queries(
        e2e_project, "queries.yml", "- query: calculate fibonacci number\n  expect: utils.py\n"
    )

    result = runner.invoke(app, ["eval", str(queries_file), "--json"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["queries"][0]["rank"] is None

    result = runner.invoke(
        app, ["eval", str(queries_file), "--json", "--limit", "50"], catch_exceptions=False
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    rank = payload["queries"][0]["rank"]
    assert rank is not None and rank > 10
    # A hit past rank 10 counts toward MRR only.
    assert payload["summary"]["recall_at_10"] == 0
    assert payload["summary"]["mrr"] == pytest.approx(1 / rank)


def test_session_eval_unknown_expect_and_refresh(e2e_project: Path) -> None:  # noqa: F811
    """An expected file missing from the index is an error, not a miss; --refresh indexes it."""
    runner.invoke(app, ["init"], catch_exceptions=False)
    result = runner.invoke(app, ["index"], catch_exceptions=False)
    assert result.exit_code == 0, result.output

    (e2e_project / "app.js").write_text(SAMPLE_APP_JS)
    queries_file = _write_queries(
        e2e_project,
        "queries.yml",
        "- query: express request handler\n  expect: app.js\n",
    )

    # Without --refresh the new file is not indexed yet.
    result = runner.invoke(app, ["eval", str(queries_file)], catch_exceptions=False)
    assert result.exit_code == 1, result.output
    assert "entry 1 ('express request handler'): expected file 'app.js'" in result.stderr
    assert "is not in the index" in result.stderr

    result = runner.invoke(
        app, ["eval", str(queries_file), "--refresh", "--json"], catch_exceptions=False
    )
    assert result.exit_code == 0, result.output
    (entry,) = json.loads(result.stdout)["queries"]
    assert entry["rank"] is not None and entry["matched_file"] == "app.js"

    # A path differing only in case gets a suggestion.
    typo_file = _write_queries(
        e2e_project, "typo.yml", "- query: calculate fibonacci\n  expect: Main.py\n"
    )
    result = runner.invoke(app, ["eval", str(typo_file)], catch_exceptions=False)
    assert result.exit_code == 1, result.output
    assert "(did you mean 'main.py'?)" in result.stderr


def test_session_eval_reports_search_failure(e2e_project: Path) -> None:  # noqa: F811
    """A daemon-side search failure exits 1 instead of scoring the query as a miss."""
    # Settings the daemon cannot parse make it fail to load the project.
    settings_dir = e2e_project / SETTINGS_DIR_NAME
    settings_dir.mkdir()
    (settings_dir / "settings.yml").write_text("include_patterns: [unclosed\n")
    queries_file = _write_queries(
        e2e_project, "queries.yml", "- query: fibonacci\n  expect: main.py\n"
    )

    result = runner.invoke(
        app, ["eval", str(queries_file), "--min-recall", "0"], catch_exceptions=False
    )
    assert result.exit_code == 1, result.output
    assert "Search failed for query 'fibonacci': Daemon error: Error loading" in result.stderr
