"""Retrieval-quality evaluation over a file of saved queries (``eval`` command)."""

from __future__ import annotations

import posixpath
import unicodedata
from collections.abc import Collection, Sequence
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

import msgspec
import yaml
from cocoindex.connectors import sqlite

from ._identity import COMMAND

_ALLOWED_KEYS = frozenset({"query", "expect", "lang", "path"})

_NO_INDEX_MESSAGE = f"Index not created yet. Run `{COMMAND} index` first."


class EvalQuery(msgspec.Struct, frozen=True):
    """One entry of a query file: a query and the files that should answer it."""

    query: str
    expect: list[str]
    lang: list[str] | None = None
    path: str | None = None


class QueryResult(msgspec.Struct, frozen=True):
    """Outcome of one query: 1-based rank of the first relevant chunk, or None on a miss."""

    query: str
    expect: list[str]
    rank: int | None
    matched_file: str | None


class EvalSummary(msgspec.Struct, frozen=True):
    total: int
    recall_at_5: float
    recall_at_10: float
    mrr: float


class EvalReport(msgspec.Struct, frozen=True):
    queries: list[QueryResult]
    summary: EvalSummary


def normalize_relative_path(raw: str) -> str:
    """Bring a user-written path (or path glob) to the relative POSIX form the index stores."""
    path = posixpath.normpath(raw.strip().replace("\\", "/"))
    if path.startswith("/") or path == "." or path == ".." or path.startswith("../"):
        raise ValueError(f"expected a path relative to the project root, got {raw!r}")
    return path


def _str_list(value: object, *, field: str, where: str) -> list[str]:
    items = [value] if isinstance(value, str) else value
    if (
        not isinstance(items, list)
        or not items
        or not all(isinstance(v, str) and v.strip() for v in items)
    ):
        raise ValueError(f"{where}: `{field}` must be a non-empty string or list of strings")
    return [v.strip() for v in items]


def parse_queries(data: object) -> list[EvalQuery]:
    """Validate the loaded YAML document and convert it to ``EvalQuery`` entries."""
    if not isinstance(data, list) or not data:
        raise ValueError("query file must be a non-empty list of entries")
    queries: list[EvalQuery] = []
    for i, entry in enumerate(data, 1):
        where = f"entry {i}"
        if not isinstance(entry, dict):
            raise ValueError(f"{where}: must be a mapping with `query` and `expect`")
        unknown = sorted(str(k) for k in entry.keys() - _ALLOWED_KEYS)
        if unknown:
            raise ValueError(f"{where}: unknown key(s): {', '.join(unknown)}")
        query = entry.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValueError(f"{where}: `query` must be a non-empty string")
        if "expect" not in entry:
            raise ValueError(f"{where}: missing `expect`")
        expect: list[str] = []
        for raw in _str_list(entry["expect"], field="expect", where=where):
            try:
                expect.append(normalize_relative_path(raw))
            except ValueError as exc:
                raise ValueError(f"{where}: {exc}") from None
        lang = entry.get("lang")
        langs = None if lang is None else _str_list(lang, field="lang", where=where)
        path = entry.get("path")
        if path is not None and (not isinstance(path, str) or not path.strip()):
            raise ValueError(f"{where}: `path` must be a non-empty string")
        if path is not None:
            try:
                path = normalize_relative_path(path)
            except ValueError as exc:
                raise ValueError(f"{where}: `path`: {exc}") from None
        queries.append(
            EvalQuery(
                query=query.strip(),
                expect=list(dict.fromkeys(expect)),
                lang=langs,
                path=path,
            )
        )
    return queries


def load_queries(path: Path) -> list[EvalQuery]:
    """Read and validate a YAML query file."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML: {exc}") from exc
    return parse_queries(data)


class UnknownExpect(NamedTuple):
    """An expected path of a query file entry that names no indexed file."""

    entry: int
    query: str
    path: str
    suggestion: str | None


def indexed_file_paths(database: Path) -> set[str]:
    """Return the distinct file paths stored in the index."""
    # Connecting would create a missing file; see find_duplicate_groups.
    if not database.is_file():
        raise ValueError(_NO_INDEX_MESSAGE)
    with closing(sqlite.connect(database, load_vec=True)) as db, db.readonly() as conn:
        tables = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'code_chunks_vec'"
        )
        if tables.fetchone() is None:
            raise ValueError(_NO_INDEX_MESSAGE)
        return {row[0] for row in conn.execute("SELECT DISTINCT file_path FROM code_chunks_vec")}


def _loose_key(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def find_unknown_expects(queries: Sequence[EvalQuery], indexed: set[str]) -> list[UnknownExpect]:
    """List expected paths that are not in the index, so a stale entry is not a silent miss.

    A path that matches an indexed one up to case or Unicode normalization gets that
    path as a suggestion.
    """
    by_key: dict[str, str] = {}
    for path in sorted(indexed):
        by_key.setdefault(_loose_key(path), path)
    return [
        UnknownExpect(entry=i, query=q.query, path=p, suggestion=by_key.get(_loose_key(p)))
        for i, q in enumerate(queries, 1)
        for p in q.expect
        if p not in indexed
    ]


def first_relevant_rank(file_paths: Sequence[str], expect: Collection[str]) -> int | None:
    """1-based position of the first result whose file is expected, or None.

    Ranks count chunks, not files: several chunks of one irrelevant file each
    push the first relevant result down.
    """
    for rank, file_path in enumerate(file_paths, 1):
        if file_path in expect:
            return rank
    return None


def score_query(query: EvalQuery, file_paths: Sequence[str]) -> QueryResult:
    rank = first_relevant_rank(file_paths, query.expect)
    return QueryResult(
        query=query.query,
        expect=query.expect,
        rank=rank,
        matched_file=None if rank is None else file_paths[rank - 1],
    )


def summarize(results: Sequence[QueryResult]) -> EvalSummary:
    """Recall@5, recall@10 and mean reciprocal rank (a miss scores 0)."""
    total = len(results)
    if total == 0:
        return EvalSummary(total=0, recall_at_5=0.0, recall_at_10=0.0, mrr=0.0)
    ranks = [r.rank for r in results]
    return EvalSummary(
        total=total,
        recall_at_5=sum(1 for r in ranks if r is not None and r <= 5) / total,
        recall_at_10=sum(1 for r in ranks if r is not None and r <= 10) / total,
        mrr=sum(1 / r for r in ranks if r is not None) / total,
    )
