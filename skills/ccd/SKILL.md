---
name: ccd
description: "This skill should be used when code search is needed (whether explicitly requested or as part of completing a task), when indexing the codebase after changes, or when the user asks about ccd, cocoindex-doc, or the codebase index. Trigger phrases include 'search the codebase', 'find code related to', 'update the index', 'ccd', 'cocoindex-doc'."
---

# ccd - Semantic Code Search & Indexing

`ccd` is the CLI for CocoIndex Doc (cocoindex-doc, a fork of CocoIndex Code), providing semantic search over the current codebase and index management.

## Ownership

The agent owns the `ccd` lifecycle for the current project — initialization, indexing, and searching. Do not ask the user to perform these steps; handle them automatically.

- **Initialization**: If `ccd search` or `ccd index` fails with an initialization error (e.g., "Not in an initialized project directory"), run `ccd init` from the project root directory, then `ccd index` to build the index, then retry the original command.
  - Exception: if `ccd index` refuses because the directory holds ccd's user settings directory (usually your home directory), do not run `ccd init` there. Run ccd from inside the project instead, or ask the user which project to use.
  - Exception: if a ccd note says the project in use is that directory (a repo below it has no project of its own), tell the user. Do not run `ccd reset` there yourself: whether it should stay a project is the user's call.
- **Index freshness**: Keep the index up to date by running `ccd index` (or `ccd search --refresh`) when the index may be stale — e.g., at the start of a session, or after making significant code changes (new files, refactors, renamed modules). There is no need to re-index between consecutive searches if no code was changed in between.
- **Installation**: If `ccd` itself is not found (command not found), refer to [management.md](references/management.md) for installation instructions and inform the user.

## Searching the Codebase

To perform a semantic search:

```bash
ccd search <query terms>
```

The query should describe the concept, functionality, or behavior to find, not exact code syntax. For example:

```bash
ccd search database connection pooling
ccd search user authentication flow
ccd search error handling retry logic
```

### Filtering Results

- **By language** (`--lang`, repeatable): restrict results to specific languages.

  ```bash
  ccd search --lang python --lang markdown database schema
  ```

- **By path** (`--path`): restrict results to a glob pattern relative to project root. If omitted, defaults to the current working directory (only results under that subdirectory are returned).

  ```bash
  ccd search --path 'src/api/*' request validation
  ```

### Pagination

Results default to the first page. To retrieve additional results:

```bash
ccd search --offset 5 --limit 5 database schema
```

If all returned results look relevant, use `--offset` to fetch the next page — there are likely more useful matches beyond the first page.

### Working with Search Results

Search results include file paths and line ranges. To explore a result in more detail:

- Use the editor's built-in file reading capabilities (e.g., the `Read` tool) to load the matched file and read lines around the returned range for full context.
- When working in a terminal without a file-reading tool, use `sed -n '<start>,<end>p' <file>` to extract a specific line range.

## Settings

To view or edit embedding model configuration, include/exclude patterns, or language overrides, see [settings.md](references/settings.md).

## Management & Troubleshooting

For installation, initialization, daemon management, troubleshooting, and cleanup commands, see [management.md](references/management.md).
