# Fork handoff

State of the cocoindex-doc fork as of 2026-12-03, written so a new Claude Code session (or a person) can pick up the work without the conversation that produced it.

## What this is

cocoindex-doc is a fork of [cocoindex-code](https://github.com/cocoindex-io/cocoindex-code) being turned into an all-local desktop search app: semantic plus keyword search over a user's own documents, with no network access after install. The command is `ccd`.

- Fork: https://github.com/billrobertson42/cocoindex-code
- Working branch: `claude/phase-0`
- Plan: https://claude.ai/artifact/EHnEzYBZ9n5t3ewZWS7CND (goal, architecture, phases 0 to 5 with checklists, phase 0 findings, risks). Read it first.

## Getting started

```
git checkout claude/phase-0
uv sync
export COCOINDEX_DISABLE_USAGE_TRACKING=1   # upstream telemetry is on by default
uv run pytest tests/
```

The first test run downloads models from Hugging Face (huggingface.co and its CDN). After that, `HF_HUB_OFFLINE=1` works.

## Commits on the branch

- `c7bd342`: adds the `eval` command (`src/cocoindex_code/_eval.py`). It runs saved queries with expected files and reports recall@5, recall@10 and MRR, with an optional `--min-recall` gate on recall@10.
- `639828f`: adds the implement-task workflow (`.claude/workflows/implement-task.js`).
- `ae03406`: renames the fork to cocoindex-doc. All names live in `src/cocoindex_code/_identity.py`.
- `1511f2c`: strengthens the eval tests after a mutation review.
- `485e4e4`: the workflow skips the skeptic step for small tasks.

The full suite passed after the rename (449 tests). The eval test commit passed its own test files plus ruff, ruff-format and mypy.

## Decisions made

- **Identity.** Distribution `cocoindex-doc`, command `ccd`, settings dir `.cocoindex_doc`, env prefix `COCOINDEX_DOC_`. The fork never reads `~/.cocoindex_code`, a project's `.cocoindex_code` or `COCOINDEX_CODE_*`, does not migrate upstream data, and excludes `.cocoindex_code/` from indexing. The import package stays `cocoindex_code` to keep the upstream diff small, so the fork and upstream cannot share one Python environment. `tests/test_identity.py` guards all of this.
- **Shipped files.** The hooks, MCP config, plugin manifests, OMP extension, skill and Docker files use the fork's names. The Dockerfile installs from the build context, because the fork is not on PyPI. Release publishing jobs run only in upstream's repository.
- **CocoIndex version.** Stay on upstream's pin (1.0.x, below 1.1) and move when upstream does.
- **Embedding model.** Keep Snowflake/snowflake-arctic-embed-xs under its Hub id. Upstream picks the query prompt by matching the id (`embedder_defaults.py`), so loading it from a file path silently drops the prompt.
- **Embedding runtime (phase 1).** Use the int8 ONNX model through OpenCV's DNN module, which RapidOCR already brings in, with onnxruntime as the fallback. Confirm with `ccd eval` that int8 does not cost recall before it becomes the default. Measured: OpenCV DNN 7 ms per call with the 23 MB int8 model, against 62 ms with the 90 MB fp32 model.
- **docling.** Deferred, to be tested later as an optional pack.
- **Upstream diff.** Keep it small. Fork-modified upstream files carry a "Modified in this fork" comment. The planned single seam in the pipeline is `process_file` in `indexer.py`.

## Phase 0 findings, briefly

The plan doc has the full numbers.

- **sqlite-vec.** Fast enough to about 250,000 chunks, roughly 80,000 pages. Partitioning by file type cuts query time about five times. Path filters fall back to a full scan and need their own query plan.
- **Install size.** torch is about 500 to 570 MB installed, against 50 to 80 MB for onnxruntime. sentence-transformers requires torch.
- **PDF.** The pypdfium2 text layer read 59 pages in 0.24 s. RapidOCR took 6.3 s per page, with 31 MB of models.
- **Live mode.** CocoIndex's `localfs` live mode uses watchdog. A move becomes a delete plus a create, a directory delete triggers a rescan, and a full rescan runs hourly by default.

## Open items

- **First real query set for `ccd eval`.** It has to be written against the user's own files, and it is the last phase 0 item.
- **Stale branch.** `claude/wip-rename` on the fork is a stale backup and can be deleted.
- **Phase 1** (see the plan): an extractor registry keyed by suffix and taking bytes, replacing `read_text()` in `process_file`; the PDF text layer per page; page and section locations in results; and the OpenCV embedder above.

## How work is done

Each task runs through the implement-task workflow. Start Claude Code in this repo and ask it to run the workflow with arguments like these:

```
{"task": "<one task from the plan, a few sentences>", "repo": "<absolute path to this checkout>", "phase": "1"}
```

The workflow runs these stages:
1. A scout sizes the task.
2. Medium and large tasks get competing designs and a judge.
3. One agent builds the change with tests.
4. The pre-commit hooks run alongside lens reviewers: correctness, local-only, fork-hygiene and tests, plus scale for large tasks. For medium and large tasks, a skeptic tries to refute each reviewer's findings.
5. A fixer addresses what survives, for up to a few rounds.

The workflow never commits. After it finishes, an independent mutation review of the new tests is run before committing: an agent breaks the guarded code on purpose and confirms that a test fails each time.

The checks are the pre-commit hooks, run one at a time with `uv run prek run --all-files <hook-id>`. gitleaks needs network access to install Go. A failure that also happens on the base commit is pre-existing and is reported as such.

## Known caveats

- **Pinned ranks.** `tests/test_eval_e2e.py::test_session_eval` asserts exact ranks recorded under paraphrase-MiniLM-L3-v2. A different torch or platform could shift a near-tie and fail it. If that happens, re-record the ranks; do not loosen the test into a range.
- **Upstream names in docs.** README sections below the fork banner still use upstream names, and the banner says how to read them.
