# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - Unreleased (Experimental Candidate)

### Added
- Initial dependency-free, offline-first Python library and CLI (`agent-run-evidence`).
- Support for schema version `1.0` run-evidence bundles with states: `queued`, `running`, `blocked`, `review`, `completed`, and `unknown`.
- Validation rules for:
  - strict timezone-aware ISO-8601 timestamps and monotonic ordering;
  - phase consistency across states, outcomes, and lifecycle timestamps;
  - rejecting liveness signals treated as success;
  - requiring explicit outcome and linked evidence before accepting `completed`;
  - rejecting foreign evidence (mismatched `task_id` / `run_id`) and stale evidence (created before the run started/created);
  - ID immutability and duplicate/conflicting record detection;
  - SHA-256 hex format validation for evidence digests (rejects trailing newlines via `fullmatch`).
- Strict file loading that rejects duplicate JSON object keys at every depth, non-standard JSON constants (`NaN`, `Infinity`, `-Infinity`), invalid UTF-8, excessive nesting depth, and files exceeding `DEFAULT_MAX_BUNDLE_BYTES` (32 MiB) with clean CLI exit code `2` and no traceback.
- Rejects `completed_at` on `unknown`-state runs (`INCONSISTENT_PHASE`).
- Human-readable (`--format text`) and machine-readable (`--format json`) CLI reporting with `--strict` mode and deterministic exit codes (`0`, `1`, `2`).
- Documented JSON Schema (`examples/schema.json`) aligned with `--strict` validation (non-blank ID patterns and conditional `completed` requirements) and synthetic positive/negative example bundles.
- Standard-library `unittest` suite covering positive and negative validation scenarios and CLI behavior.
