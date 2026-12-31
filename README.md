# Agent Run Evidence (`agent-run-evidence`)

> **Status:** Experimental pre-release candidate (`0.1.0`).
> No external users, production adoption, or endorsements are claimed.
> Licensed under the [MIT License](LICENSE).

`agent-run-evidence` is a small, portable, **offline-first**, standard-library-only Python library and CLI for checking the structural and temporal consistency of AI agent task status reports and completion evidence.

## Why This Exists

When multiple AI agents run tasks asynchronously, it is easy to hit silent failure modes:

- **Liveness mistaken for success**: a running process or recent heartbeat gets reported as `succeeded`.
- **Completion without proof**: a task is marked `completed` with no outcome or no linked artifact.
- **Stale or foreign artifacts**: an older output or an artifact from a different `(task_id, run_id)` is attached to a new run.
- **Contradictory lifecycle timestamps**: `completed_at` precedes `started_at`, or naive timestamps mix time zones.
- **Mutable IDs and conflicting duplicates**: the same `(task_id, run_id)` appears twice with different states or outcomes.

`agent-run-evidence` validates JSON run-evidence bundles locally against a strict schema (`1.0`) and reports human-readable text or machine-readable JSON findings with deterministic exit codes.

## Features

- **Dependency-free**: Python standard library only (`>=3.10`).
- **Offline-first & portable**: no network calls, no API keys, no cloud/storage integrations; designed for Windows and Linux; source execution tested on Windows.
- **Lifecycle states**: `queued`, `running`, `blocked`, `review`, `completed`, `unknown`.
- **Core invariants**:
  - strict UTF-8 JSON parsing that rejects duplicate object keys at every depth and non-standard constants (`NaN`, `Infinity`, `-Infinity`);
  - timezone-aware ISO-8601 timestamps with monotonic ordering;
  - phase consistency between `state`, `outcome`, and lifecycle timestamps (including rejecting `completed_at` on `unknown` runs);
  - explicit rejection of liveness signals treated as success (`LIVENESS_AS_SUCCESS`, `ALIVE_PROCESS_MARKED_COMPLETED`, `EXIT_CODE_OUTCOME_MISMATCH`);
  - completion requires an explicit `outcome` (`succeeded`, `failed`, `cancelled`, `skipped`), `completed_at`, and at least one linked evidence item;
  - evidence must match the parent run's `(task_id, run_id)` (`FOREIGN_EVIDENCE`) and cannot predate the run (`STALE_EVIDENCE`);
  - ID immutability (`ID_MUTATION`, `RUN_ID_REUSED_ACROSS_TASKS`) and duplicate/conflict detection (`DUPLICATE_IDENTICAL_RECORD`, `DUPLICATE_CONFLICTING_RECORD`, `DUPLICATE_CONFLICTING_EVIDENCE`);
  - optional SHA-256 hex format validation (no trailing newlines) and warnings for host-specific absolute artifact paths.

## Project Layout

```text
.
├── pyproject.toml
├── src/agent_run_evidence/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── models.py
│   └── validator.py
├── examples/
│   ├── schema.json
│   ├── valid_completed_run.json
│   ├── valid_in_progress_run.json
│   ├── invalid_fake_green.json
│   ├── invalid_stale_artifact.json
│   ├── invalid_foreign_artifact.json
│   └── invalid_duplicate_conflict.json
├── tests/
│   └── test_validator.py
├── CHANGELOG.md
├── LICENSE
└── SECURITY.md
```

## Quick Start

Run directly from source (truly offline, no install or build dependencies required):

```bash
# Linux / macOS
PYTHONPATH=src python3 -m agent_run_evidence validate examples/valid_completed_run.json

# Windows PowerShell
$env:PYTHONPATH = "src"
python -m agent_run_evidence validate examples/valid_completed_run.json
```

### Optional Local Virtualenv Install

Packaging metadata uses `setuptools>=68.0` as its build backend. The runtime library itself has zero dependencies, but building an editable package in a fresh virtual environment requires `setuptools` to be available in that build environment (for example, pre-installed locally when working offline):

```bash
# Only if setuptools>=68.0 is already installed in your venv
python -m pip install --no-index --no-build-isolation --no-deps -e .
agent-run-evidence validate examples/valid_completed_run.json
```

On a fresh Python 3.14 virtual environment where only `pip` is bundled and `setuptools` is not pre-installed, offline packaging will fail with `BackendUnavailable: Cannot import 'setuptools.build_meta'`. Use source execution with `PYTHONPATH=src` instead when working fully offline without build tools.

### Example Commands

The examples below assume `PYTHONPATH=src` is set (as in Quick Start) or that the package is installed into your active virtual environment:

Validate a valid bundle (text output, exit code `0`):

```bash
# Linux / macOS
PYTHONPATH=src python3 -m agent_run_evidence validate examples/valid_completed_run.json

# Windows PowerShell (with $env:PYTHONPATH = "src" set)
python -m agent_run_evidence validate examples/valid_completed_run.json
```

Validate a failing bundle (JSON output, exit code `1`):

```bash
# Linux / macOS
PYTHONPATH=src python3 -m agent_run_evidence validate examples/invalid_fake_green.json --format json

# Windows PowerShell (with $env:PYTHONPATH = "src" set)
python -m agent_run_evidence validate examples/invalid_fake_green.json --format json
```

Treat warnings (such as `UNKNOWN_STATE`, `UNKNOWN_FIELD`, or `DUPLICATE_IDENTICAL_RECORD`) as failures:

```bash
# Linux / macOS
PYTHONPATH=src python3 -m agent_run_evidence validate examples/valid_in_progress_run.json --strict

# Windows PowerShell (with $env:PYTHONPATH = "src" set)
python -m agent_run_evidence validate examples/valid_in_progress_run.json --strict
```

### Exit Codes

| Code | Meaning |
|------|---------|
| `0`  | Valid bundle (no errors; in `--strict` mode also no warnings). |
| `1`  | Validation failed (one or more errors, or warnings under `--strict`). |
| `2`  | Input or CLI error (missing/unreadable file, invalid UTF-8, malformed JSON, duplicate object keys, non-standard JSON constants such as `NaN`/`Infinity`, or size/depth limits exceeded). |

## Input Schema Overview (`1.0`)

A formal JSON Schema (Draft 2020-12) is included at [examples/schema.json](examples/schema.json).

> **Strict vs. default mode:** `examples/schema.json` sets `"additionalProperties": false` to match `--strict` mode. In default (non-strict) mode, the Python validator emits `UNKNOWN_FIELD` warnings for unrecognized keys rather than failing. Both require non-blank strings for identifiers and enforce that `completed` runs declare `outcome`, `completed_at`, and non-empty `evidence` (while non-completed runs may not set `outcome` or `completed_at`).

Top-level fields:
- `schema_version` (required): `"1.0"`
- `bundle_id` (optional): non-blank string
- `generated_at` (optional): timezone-aware ISO-8601 timestamp
- `runs` (required): non-empty array of run objects

Each run requires `task_id`, `run_id`, `state`, `created_at`, and `updated_at`. Completed runs also require `outcome`, `completed_at`, and at least one linked `evidence` object whose `task_id` and `run_id` match the run and whose `created_at` does not predate it.

## Running Tests

```bash
python -m unittest discover -s tests -v
```

## Limitations

- **Structural validation, not cryptographic verification or attestation**: passing validation checks internal consistency of the JSON bundle (including 64-character hex formatting of optional `sha256` fields), **not** cryptographic signatures, artifact authenticity, or that an agent genuinely executed the described work.
- **No external verification**: this tool does not hash files on disk, contact external APIs, inspect git repositories, or scan artifacts for secrets.
- **Single-bundle scope**: deduplication and ID immutability checks run within one bundle file.
- **Experimental API**: field names and error codes may evolve before `1.0.0`.

## About the Maintainer's Focus Area

This utility grows out of ongoing independent work on AI-agent coordination systems, result verification, version-control workflows, and task-management user interfaces. It is a clean, standalone implementation of general run-verification concepts and contains no private logs, credentials, or internal system integrations.
