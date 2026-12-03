"""CLI tests for `eval` with search results stubbed, so ranks are exact by construction."""

import json
import struct
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import Result
from cocoindex.connectors import sqlite
from typer.testing import CliRunner

from cocoindex_code import cli, settings
from cocoindex_code._identity import COMMAND, ENV_DIR
from cocoindex_code.protocol import SearchResponse, SearchResult

QUERIES_YML = """\
- query: first hit
  expect: a.py
- query: seventh hit
  expect: b.py
  lang: python
- query: ninth hit
  expect: c.py
  path: 'lib/*'
- query: no hit
  expect: d.py
"""

# File paths the stubbed search returns per query: ranks 1, 7, 9 and a miss, so
# recall@5 (0.25), recall@10 (0.75) and MRR (about 0.313) all differ.
SEARCH_RESULTS = {
    "first hit": ["a.py", "x.py"],
    "seventh hit": ["x.py"] * 6 + ["b.py", "a.py"],
    "ninth hit": ["x.py"] * 8 + ["c.py"],
    "no hit": ["x.py"] * 10,
}

TEXT_REPORT = (
    "Rank  Query\n"
    "   1  first hit\n"
    "   7  seventh hit\n"
    "   9  ninth hit\n"
    "miss  no hit\n"
    "\n"
    "Queries: 4  recall@5: 0.250  recall@10: 0.750  MRR: 0.313\n"
)

NO_INDEX_ERROR = f"Eval failed: Index not created yet. Run `{COMMAND} index` first.\n"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(ENV_DIR, str(tmp_path / "user"))
    settings.save_user_settings(settings.default_user_settings())
    settings.save_project_settings(tmp_path, settings.default_project_settings())
    return tmp_path


@pytest.fixture
def search_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []

    def fake_search(**kwargs: object) -> SearchResponse:
        calls.append(kwargs)
        paths = SEARCH_RESULTS[str(kwargs["query"])]
        return SearchResponse(
            success=True,
            results=[SearchResult(p, "python", "", 1, 1, 0.5) for p in paths],
        )

    monkeypatch.setattr(cli, "_search_with_wait_spinner", fake_search)
    return calls


def _write_index(project: Path, file_paths: list[str]) -> Path:
    path: Path = settings.target_sqlite_db_path(project)
    with closing(sqlite.connect(path, load_vec=True)) as db, db.transaction() as conn:
        conn.execute(
            "CREATE VIRTUAL TABLE code_chunks_vec USING vec0("
            "id INTEGER PRIMARY KEY, +file_path TEXT, embedding float[2])"
        )
        conn.executemany(
            "INSERT INTO code_chunks_vec VALUES (?, ?, ?)",
            [(i, p, struct.pack("ff", 1.0, 0.0)) for i, p in enumerate(file_paths)],
        )
    return path


@pytest.fixture
def index(project: Path) -> Path:
    return _write_index(project, ["a.py", "b.py", "c.py", "d.py", "x.py"])


def _eval(project: Path, *args: str) -> Result:
    queries_file = project.parent / "queries.yml"
    queries_file.write_text(QUERIES_YML)
    return CliRunner().invoke(cli.app, ["eval", str(queries_file), *args])


def test_eval_text_report(
    project: Path, index: Path, search_calls: list[dict[str, object]]
) -> None:
    result = _eval(project)
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout == TEXT_REPORT
    assert [(c["query"], c["languages"], c["paths"], c["limit"]) for c in search_calls] == [
        ("first hit", None, None, 10),
        ("seventh hit", ["python"], None, 10),
        ("ninth hit", None, ["lib/*"], 10),
        ("no hit", None, None, 10),
    ]


def test_eval_json_report(project: Path, index: Path, search_calls: object) -> None:
    result = _eval(project, "--json")
    assert result.exit_code == 0, (result.output, result.exception)
    assert json.loads(result.stdout) == {
        "queries": [
            {"query": "first hit", "expect": ["a.py"], "rank": 1, "matched_file": "a.py"},
            {"query": "seventh hit", "expect": ["b.py"], "rank": 7, "matched_file": "b.py"},
            {"query": "ninth hit", "expect": ["c.py"], "rank": 9, "matched_file": "c.py"},
            {"query": "no hit", "expect": ["d.py"], "rank": None, "matched_file": None},
        ],
        "summary": {
            "total": 4,
            "recall_at_5": 0.25,
            "recall_at_10": 0.75,
            "mrr": pytest.approx((1 + 1 / 7 + 1 / 9) / 4),
        },
    }


@pytest.mark.parametrize("min_recall", ["0.75", "0.5"])
def test_eval_min_recall_passes_at_or_below_recall_at_10(
    project: Path, index: Path, search_calls: object, min_recall: str
) -> None:
    # 0.5 is above recall@5 (0.25) and MRR (0.313): only a gate on recall@10 passes it.
    result = _eval(project, "--min-recall", min_recall)
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stdout == TEXT_REPORT
    assert result.stderr == ""


def test_eval_min_recall_fails_above_recall_at_10(
    project: Path, index: Path, search_calls: object
) -> None:
    result = _eval(project, "--min-recall", "0.76")
    assert result.exit_code == 1
    assert result.stdout == TEXT_REPORT
    assert result.stderr == "recall@10 0.750 is below --min-recall 0.76\n"


def test_eval_without_index_file(project: Path, search_calls: object) -> None:
    db_path = settings.target_sqlite_db_path(project)
    result = _eval(project)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == NO_INDEX_ERROR
    # Checking for the index must not create an empty database.
    assert not db_path.exists()


def test_eval_without_index_table(project: Path, search_calls: object) -> None:
    db_path = settings.target_sqlite_db_path(project)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite.connect(db_path, load_vec=True)) as db, db.transaction() as conn:
        conn.execute("CREATE TABLE other (x INTEGER)")
    result = _eval(project)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == NO_INDEX_ERROR
