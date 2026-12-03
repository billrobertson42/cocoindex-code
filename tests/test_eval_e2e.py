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

# Decoys on nearby topics, so expected files do not rank 1 to 3 by default.
# Each file is one chunk, so ranks below are file ranks under the test model.
# Each expected file's score is at least 0.015 from its neighbours'.
DECOY_FILES = {
    "math_factorial.py": '''\
"""Factorial helpers."""

def factorial(n: int) -> int:
    """Compute n factorial iteratively."""
    result = 1
    for i in range(2, n + 1):
        result *= i
    return result
''',
    "math_primes.py": '''\
"""Prime number helpers."""

def is_prime(n: int) -> bool:
    """Check whether n is a prime number."""
    if n < 2:
        return False
    return all(n % d for d in range(2, int(n ** 0.5) + 1))
''',
    "math_gcd.py": '''\
"""Greatest common divisor."""

def gcd(a: int, b: int) -> int:
    """Euclid's algorithm for the greatest common divisor."""
    while b:
        a, b = b, a % b
    return a
''',
    "sequences.py": '''\
"""Number sequences."""

def triangular_numbers(count: int) -> list[int]:
    """Return the first count triangular numbers."""
    return [k * (k + 1) // 2 for k in range(1, count + 1)]
''',
    "power.py": '''\
"""Exponentiation."""

def fast_power(base: int, exp: int) -> int:
    """Raise base to exp by repeated squaring."""
    result = 1
    while exp:
        if exp & 1:
            result *= base
        base *= base
        exp >>= 1
    return result
''',
    "sorting.py": '''\
"""Sorting algorithms."""

def bubble_sort(items: list[int]) -> list[int]:
    """Sort a list of numbers with bubble sort."""
    items = list(items)
    for i in range(len(items)):
        for j in range(len(items) - i - 1):
            if items[j] > items[j + 1]:
                items[j], items[j + 1] = items[j + 1], items[j]
    return items
''',
    "strings.py": '''\
"""String helpers."""

def reverse_words(text: str) -> str:
    """Reverse the order of words in a sentence."""
    return " ".join(reversed(text.split()))
''',
    "cache.py": '''\
"""Caching."""

def memoize(func):
    """Cache results of a recursive function."""
    cache = {}
    def wrapper(n):
        if n not in cache:
            cache[n] = func(n)
        return cache[n]
    return wrapper
''',
    "geometry.py": '''\
"""Geometry."""

def circle_area(radius: float) -> float:
    """Calculate the area of a circle."""
    return 3.14159 * radius * radius
''',
    "stats.py": '''\
"""Statistics."""

def mean(values: list[float]) -> float:
    """Calculate the arithmetic mean of numbers."""
    return sum(values) / len(values)
''',
}

EVAL_QUERIES_YML = """\
- query: calculate fibonacci number
  expect: main.py
- query: database connection
  expect: [./lib/database.py, utils.py]
  lang: python
- query: calculate the average
  expect: [math_factorial.py, main.py]
- query: greatest common divisor
  expect: utils.py
- query: parse a csv line
  expect: utils.py
  path: 'lib/*'
- query: calculate fibonacci number
  expect: main.py
  lang: javascript
"""

# (rank, matched_file) per query of EVAL_QUERIES_YML.
EXPECTED_RANKS = [
    (1, "main.py"),
    (1, "lib/database.py"),
    # stats.py ranks first; main.py beats math_factorial.py.
    (2, "main.py"),
    # Six decoys outrank utils.py: a hit for recall@10 but not recall@5.
    (7, "utils.py"),
    # The path filter excludes utils.py.
    (None, None),
    # The language filter excludes main.py (the corpus has no JavaScript).
    (None, None),
]
EXPECTED_MRR = (1 + 1 + 1 / 2 + 1 / 7) / 6

EXPECTED_TEXT_REPORT = (
    "Rank  Query\n"
    "   1  calculate fibonacci number\n"
    "   1  database connection\n"
    "   2  calculate the average\n"
    "   7  greatest common divisor\n"
    "miss  parse a csv line\n"
    "miss  calculate fibonacci number\n"
    "\n"
    "Queries: 6  recall@5: 0.500  recall@10: 0.667  MRR: 0.440\n"
)


def _write_queries(project: Path, name: str, text: str) -> Path:
    # Outside the project so the query file itself is not indexed.
    queries_file = project.parent / name
    queries_file.write_text(text)
    return queries_file


def test_session_eval(e2e_project: Path) -> None:  # noqa: F811
    """Init → index → eval scores saved queries; --min-recall gates the exit code."""
    for name, text in DECOY_FILES.items():
        (e2e_project / name).write_text(text)
    runner.invoke(app, ["init"], catch_exceptions=False)
    result = runner.invoke(app, ["index"], catch_exceptions=False)
    assert result.exit_code == 0, result.output

    queries_file = _write_queries(e2e_project, "queries.yml", EVAL_QUERIES_YML)

    result = runner.invoke(app, ["eval", str(queries_file), "--json"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert [(q["rank"], q["matched_file"]) for q in payload["queries"]] == EXPECTED_RANKS
    assert [q["expect"] for q in payload["queries"]] == [
        ["main.py"],
        ["lib/database.py", "utils.py"],
        ["math_factorial.py", "main.py"],
        ["utils.py"],
        ["utils.py"],
        ["main.py"],
    ]
    assert payload["summary"] == {
        "total": 6,
        "recall_at_5": pytest.approx(3 / 6),
        "recall_at_10": pytest.approx(4 / 6),
        "mrr": pytest.approx(EXPECTED_MRR),
    }

    result = runner.invoke(app, ["eval", str(queries_file)], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert result.stdout == EXPECTED_TEXT_REPORT

    # Scores do not depend on the working directory.
    os.chdir(e2e_project / "lib")
    result = runner.invoke(app, ["eval", str(queries_file), "--json"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == payload
    os.chdir(e2e_project)

    # The gate reads recall@10 (0.667), not recall@5 (0.5) or MRR (0.44).
    result = runner.invoke(
        app, ["eval", str(queries_file), "--min-recall", "0.6"], catch_exceptions=False
    )
    assert result.exit_code == 0, result.output
    result = runner.invoke(
        app, ["eval", str(queries_file), "--min-recall", "0.7"], catch_exceptions=False
    )
    assert result.exit_code == 1
    assert "recall@10 0.667 is below --min-recall 0.7" in result.stderr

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

    result = runner.invoke(app, ["eval", str(queries_file)], catch_exceptions=False)
    assert result.exit_code == 1, result.output
    assert "Search failed for query 'fibonacci': Daemon error: Error loading" in result.stderr
    # The failure stops the run: no report, and not the later index check.
    assert result.stdout == ""
    assert "Eval failed" not in result.stderr
