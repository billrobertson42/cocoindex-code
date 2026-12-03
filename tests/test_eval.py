"""Unit tests for `ccc eval` scoring and query-file parsing."""

from pathlib import Path

import pytest

from cocoindex_code._eval import (
    EvalQuery,
    QueryResult,
    UnknownExpect,
    find_unknown_expects,
    first_relevant_rank,
    load_queries,
    parse_queries,
    score_query,
    summarize,
)


def _result(rank: int | None) -> QueryResult:
    return QueryResult(query="q", expect=["a.py"], rank=rank, matched_file=None)


# --- first_relevant_rank ------------------------------------------------------


def test_rank_hit_at_first_position() -> None:
    assert first_relevant_rank(["a.py", "b.py"], {"a.py"}) == 1


def test_rank_hit_further_down() -> None:
    assert first_relevant_rank(["x.py", "y.py", "a.py"], {"a.py"}) == 3


def test_rank_counts_chunks_not_files() -> None:
    # Three chunks of one irrelevant file each consume a rank.
    assert first_relevant_rank(["x.py", "x.py", "x.py", "a.py"], {"a.py"}) == 4


def test_rank_several_chunks_of_expected_file_count_once() -> None:
    assert first_relevant_rank(["x.py", "a.py", "a.py", "a.py"], {"a.py"}) == 2
    result = score_query(EvalQuery("q", ["a.py"]), ["x.py", "a.py", "a.py"])
    assert summarize([result]).mrr == pytest.approx(0.5)


def test_rank_miss() -> None:
    assert first_relevant_rank(["x.py", "y.py"], {"a.py"}) is None
    assert first_relevant_rank([], {"a.py"}) is None


def test_score_query_records_matched_file() -> None:
    # The earliest expected file in the results wins, not the first one listed.
    result = score_query(EvalQuery("q", ["a.py", "b.py"]), ["x.py", "b.py", "a.py"])
    assert result.rank == 2
    assert result.matched_file == "b.py"
    miss = score_query(EvalQuery("q", ["a.py"]), ["x.py"])
    assert miss.rank is None and miss.matched_file is None


# --- summarize ----------------------------------------------------------------


def test_summarize_recall_and_mrr() -> None:
    summary = summarize([_result(1), _result(4), _result(7), _result(None)])
    assert summary.total == 4
    assert summary.recall_at_5 == pytest.approx(2 / 4)
    assert summary.recall_at_10 == pytest.approx(3 / 4)
    assert summary.mrr == pytest.approx((1 + 1 / 4 + 1 / 7 + 0) / 4)


def test_summarize_rank_beyond_ten_counts_only_toward_mrr() -> None:
    summary = summarize([_result(20)])
    assert summary.recall_at_10 == 0.0
    assert summary.mrr == pytest.approx(1 / 20)


def test_summarize_boundaries_are_inclusive() -> None:
    summary = summarize([_result(5), _result(10)])
    assert summary.recall_at_5 == pytest.approx(0.5)
    assert summary.recall_at_10 == 1.0


def test_summarize_boundaries_are_exclusive_above() -> None:
    summary = summarize([_result(6)])
    assert summary.recall_at_5 == 0.0
    assert summary.recall_at_10 == 1.0
    summary = summarize([_result(11)])
    assert summary.recall_at_10 == 0.0
    assert summary.mrr == pytest.approx(1 / 11)


# --- query file parsing -------------------------------------------------------


def test_load_queries_string_and_list_expect(tmp_path: Path) -> None:
    path = tmp_path / "queries.yml"
    path.write_text(
        "- query: fibonacci\n"
        "  expect: ./main.py\n"
        "- query: database connection\n"
        "  expect: [lib/database.py, 'lib\\db.py', lib/database.py]\n"
        "  lang: python\n"
        "  path: 'lib/*'\n"
        "- query: anything\n"
        "  expect: a.py\n"
        "  lang: [python, javascript]\n"
        "- query: prefixed glob\n"
        "  expect: ./lib/database.py\n"
        "  path: '.\\lib\\*'\n"
    )
    queries = load_queries(path)
    assert queries == [
        EvalQuery("fibonacci", ["main.py"]),
        EvalQuery("database connection", ["lib/database.py", "lib/db.py"], ["python"], "lib/*"),
        EvalQuery("anything", ["a.py"], ["python", "javascript"]),
        EvalQuery("prefixed glob", ["lib/database.py"], None, "lib/*"),
    ]


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("lib/./x.py", "lib/x.py"),
        ("a//b.py", "a/b.py"),
        ("lib/../main.py", "main.py"),
        ("  lib/x.py  ", "lib/x.py"),
    ],
)
def test_parse_queries_normalizes_paths(raw: str, normalized: str) -> None:
    (expect_query,) = parse_queries([{"query": "q", "expect": raw}])
    assert expect_query.expect == [normalized]
    (path_query,) = parse_queries([{"query": "q", "expect": "a.py", "path": raw}])
    assert path_query.path == normalized


def test_parse_queries_strips_whitespace() -> None:
    queries = parse_queries(
        [
            {"query": "  q  ", "expect": " a.py ", "lang": " python ", "path": "  lib/*  "},
            {"query": "q", "expect": ["a.py"], "lang": [" python ", "rust\n"]},
        ]
    )
    assert queries == [
        EvalQuery("q", ["a.py"], ["python"], "lib/*"),
        EvalQuery("q", ["a.py"], ["python", "rust"]),
    ]


@pytest.mark.parametrize("raw", [".", "..", "a/../..", "./", "  ..  "])
def test_parse_queries_rejects_paths_outside_root(raw: str) -> None:
    with pytest.raises(ValueError, match="entry 1: expected a path relative"):
        parse_queries([{"query": "q", "expect": raw}])
    with pytest.raises(ValueError, match="entry 1: `path`: expected a path relative"):
        parse_queries([{"query": "q", "expect": "a.py", "path": raw}])


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (None, "non-empty list"),
        ([], "non-empty list"),
        ({"query": "q", "expect": "a.py"}, "non-empty list"),
        (["q"], "entry 1: must be a mapping"),
        ([{"expect": "a.py"}], "entry 1: `query`"),
        ([{"query": "  ", "expect": "a.py"}], "entry 1: `query`"),
        ([{"query": "q"}], "entry 1: missing `expect`"),
        ([{"query": "q", "expect": []}], "entry 1: `expect`"),
        ([{"query": "q", "expect": [1]}], "entry 1: `expect`"),
        ([{"query": "q", "expect": "/abs/a.py"}], "entry 1: expected a path relative"),
        ([{"query": "q", "expect": "../a.py"}], "entry 1: expected a path relative"),
        ([{"query": "q", "expect": "a.py", "lang": 3}], "entry 1: `lang`"),
        ([{"query": "q", "expect": "a.py", "path": ["a"]}], "entry 1: `path`"),
        ([{"query": "q", "expect": "a.py", "path": "/abs/*"}], "entry 1: `path`: expected"),
        ([{"query": "q", "expect": "a.py", "path": "../*"}], "entry 1: `path`: expected"),
        (
            [{"query": "q", "expect": "a.py"}, {"query": "q", "expect": "a.py", "limit": 3}],
            "entry 2: unknown key(s): limit",
        ),
    ],
)
def test_parse_queries_rejects_invalid(data: object, message: str) -> None:
    with pytest.raises(ValueError) as excinfo:
        parse_queries(data)
    assert message in str(excinfo.value)


def test_load_queries_invalid_yaml(tmp_path: Path) -> None:
    path = tmp_path / "queries.yml"
    path.write_text("- query: [unclosed\n")
    with pytest.raises(ValueError, match="invalid YAML"):
        load_queries(path)


# --- find_unknown_expects -----------------------------------------------------


def test_unknown_expects_empty_when_all_indexed() -> None:
    queries = [EvalQuery("q1", ["a.py", "lib/b.py"]), EvalQuery("q2", ["a.py"])]
    assert find_unknown_expects(queries, {"a.py", "lib/b.py", "c.py"}) == []


def test_unknown_expects_names_entry_and_path() -> None:
    queries = [EvalQuery("q1", ["a.py"]), EvalQuery("q2", ["a.py", "gone.py"])]
    assert find_unknown_expects(queries, {"a.py"}) == [
        UnknownExpect(entry=2, query="q2", path="gone.py", suggestion=None)
    ]


def test_unknown_expects_suggests_case_and_normalization_variants() -> None:
    nfd = "lib/cafe\u0301.py"
    nfc = "lib/caf\u00e9.py"
    queries = [EvalQuery("q1", ["Lib/Database.py"]), EvalQuery("q2", [nfc])]
    assert find_unknown_expects(queries, {"lib/database.py", nfd}) == [
        UnknownExpect(entry=1, query="q1", path="Lib/Database.py", suggestion="lib/database.py"),
        UnknownExpect(entry=2, query="q2", path=nfc, suggestion=nfd),
    ]
