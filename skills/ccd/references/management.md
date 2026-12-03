# ccd Management

## Installation

CocoIndex Doc (cocoindex-doc) is a fork of CocoIndex Code and is not published on PyPI. Install it from a checkout of its repository, run from the checkout's root:

```bash
uv tool install --force --editable '.[full]'   # batteries included (local embeddings via sentence-transformers)
uv tool install --force --editable .           # slim (LiteLLM-only; requires an embedding provider)
```

The `[full]` extra pulls in `sentence-transformers` so the first-run default (local embeddings, no API key) works out of the box.

To upgrade, update the checkout (`git pull`) and run the same install command again.

After installation, the `ccd` command is available globally.

## Project Initialization

Run from the root directory of the project to index:

```bash
ccd init
```

**First run (global settings don't exist yet)** — `ccd init` prompts interactively for the embedding provider (sentence-transformers / litellm) and model, then runs a one-off test embed via the daemon to confirm the model works. Accept the defaults for the sentence-transformers path, or pick litellm and enter a model identifier.

**Subsequent runs** (global settings already exist) — prompts are skipped; only project settings and `.gitignore` are set up.

To skip the interactive prompts on the first run (e.g. in a script or container), pass `--litellm-model MODEL`:

```bash
ccd init --litellm-model openai/text-embedding-3-small
```

This is also the only way to pick a LiteLLM model when stdin isn't a TTY and you've done a slim install.

`ccd init` creates:
- `~/.cocoindex_doc/global_settings.yml` (user-level, embedding config + env vars).
- `.cocoindex_doc/settings.yml` (project-level, include/exclude patterns).

If `.git` exists in the directory, `.cocoindex_doc/` is automatically added to `.gitignore`.

Use `-f` to skip the confirmation prompt if `ccd init` detects a potential parent project root.

After initialization, edit the settings files if needed (see [settings.md](settings.md) for format details), then run `ccd index` to build the initial index. If the model test printed `[FAIL]` during `init`, edit `global_settings.yml` (and optionally add API keys under the commented `envs:` block) and verify with `ccd doctor` before indexing.

## Troubleshooting

### Diagnostics

Run `ccd doctor` to check system health end-to-end:

```bash
ccd doctor
```

This checks global settings, daemon status, embedding model (runs a test embedding), and — if run from within a project — file matching (walks files using the same logic as the indexer) and index status. Results stream incrementally. Always points to `daemon.log` at the end for further investigation.

### Checking Project Status

To view the current project's index status:

```bash
ccd status
```

This shows whether indexing is ongoing and index statistics.

### Daemon Management

The daemon starts automatically on first use. To check its status:

```bash
ccd daemon status
```

This shows whether the daemon is running, its version, uptime, and loaded projects.

To restart the daemon (useful if it gets into a bad state):

```bash
ccd daemon restart
```

To stop the daemon:

```bash
ccd daemon stop
```

## Cleanup

To reset a project's index (removes databases, keeps settings):

```bash
ccd reset
```

To fully remove all CocoIndex Doc data for a project (including settings):

```bash
ccd reset --all
```

Both commands prompt for confirmation. Use `-f` to skip.
