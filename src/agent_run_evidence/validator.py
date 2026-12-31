"""Core offline validation logic for agent run evidence bundles."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Any

from .models import (
    RunState,
    Severity,
    TerminalOutcome,
    ValidationIssue,
    ValidationReport,
    ValidationSummary,
)

SUPPORTED_SCHEMA_VERSION = "1.0"
DEFAULT_MAX_BUNDLE_BYTES = 32 * 1024 * 1024  # 32 MiB safety ceiling

_ALLOWED_STATES = frozenset(state.value for state in RunState)
_ALLOWED_OUTCOMES = frozenset(outcome.value for outcome in TerminalOutcome)
_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_ISO_TZ_RE = re.compile(r"(Z|[+-]\d{2}:\d{2})\Z")

_TOP_LEVEL_KEYS = frozenset({"schema_version", "bundle_id", "generated_at", "runs"})
_RUN_ALLOWED_KEYS = frozenset(
    {
        "task_id",
        "run_id",
        "previous_task_id",
        "previous_run_id",
        "state",
        "outcome",
        "summary",
        "blocked_reason",
        "created_at",
        "updated_at",
        "started_at",
        "completed_at",
        "liveness",
        "evidence",
    }
)
_LIVENESS_ALLOWED_KEYS = frozenset({"process_alive", "last_heartbeat_at", "exit_code"})
_EVIDENCE_ALLOWED_KEYS = frozenset(
    {"evidence_id", "kind", "task_id", "run_id", "created_at", "label", "path", "sha256"}
)


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON object key '{key}'.")
        obj[key] = value
    return obj


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant '{token}' is not allowed.")


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse a strict timezone-aware ISO-8601 timestamp string."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or "T" not in raw:
        return None
    if not _ISO_TZ_RE.search(raw):
        return None
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _is_windows_or_posix_abs_path(raw_path: str) -> bool:
    if raw_path.startswith(("/", "\\")):
        return True
    if len(raw_path) >= 3 and raw_path[0].isalpha() and raw_path[1] == ":" and raw_path[2] in ("/", "\\"):
        return True
    return False


def _build_report(
    *,
    strict: bool,
    schema_version: str | None,
    bundle_id: str | None,
    issues: list[ValidationIssue],
    total_records: int,
    unique_runs: int,
    dup_identical: int,
    dup_conflicting: int,
    state_counts: dict[str, int],
) -> ValidationReport:
    error_count = sum(1 for item in issues if item.severity == Severity.ERROR)
    warning_count = sum(1 for item in issues if item.severity == Severity.WARNING)
    valid = error_count == 0 and (not strict or warning_count == 0)
    summary = ValidationSummary(
        total_records=total_records,
        unique_runs=unique_runs,
        duplicate_identical_records=dup_identical,
        duplicate_conflicting_records=dup_conflicting,
        error_count=error_count,
        warning_count=warning_count,
        state_counts=state_counts,
    )
    return ValidationReport(
        valid=valid,
        strict=strict,
        schema_version=schema_version,
        bundle_id=bundle_id,
        summary=summary,
        issues=tuple(issues),
    )


def validate_bundle(data: Any, *, strict: bool = False) -> ValidationReport:
    """Validate a decoded JSON run-evidence bundle in memory."""
    issues: list[ValidationIssue] = []

    def add_error(code: str, path: str, message: str) -> None:
        issues.append(ValidationIssue(code=code, severity=Severity.ERROR, path=path, message=message))

    def add_warning(code: str, path: str, message: str) -> None:
        issues.append(ValidationIssue(code=code, severity=Severity.WARNING, path=path, message=message))

    if not isinstance(data, dict):
        add_error("INVALID_ROOT", "$", "Bundle root must be a JSON object.")
        return _build_report(
            strict=strict,
            schema_version=None,
            bundle_id=None,
            issues=issues,
            total_records=0,
            unique_runs=0,
            dup_identical=0,
            dup_conflicting=0,
            state_counts={},
        )

    for key in sorted(data.keys()):
        if key not in _TOP_LEVEL_KEYS:
            add_warning("UNKNOWN_FIELD", f"$.{key}", f"Unexpected top-level field '{key}'.")

    schema_version = data.get("schema_version")
    if schema_version != SUPPORTED_SCHEMA_VERSION:
        add_error(
            "UNSUPPORTED_SCHEMA_VERSION",
            "$.schema_version",
            f"Expected schema_version '{SUPPORTED_SCHEMA_VERSION}', got {schema_version!r}.",
        )
        schema_version_str = schema_version if isinstance(schema_version, str) else None
    else:
        schema_version_str = schema_version

    bundle_id = data.get("bundle_id")
    if bundle_id is not None and not _is_non_empty_str(bundle_id):
        add_error("INVALID_BUNDLE_ID", "$.bundle_id", "bundle_id must be a non-empty string when provided.")
        bundle_id_str = None
    else:
        bundle_id_str = bundle_id.strip() if isinstance(bundle_id, str) else None

    generated_at_dt: datetime | None = None
    if "generated_at" in data and data["generated_at"] is not None:
        generated_at_dt = _parse_timestamp(data["generated_at"])
        if generated_at_dt is None:
            add_error(
                "INVALID_TIMESTAMP",
                "$.generated_at",
                "generated_at must be a timezone-aware ISO-8601 timestamp (e.g. '2026-01-15T10:00:00Z').",
            )

    runs = data.get("runs")
    if not isinstance(runs, list):
        add_error("INVALID_RUNS", "$.runs", "runs must be a JSON array.")
        return _build_report(
            strict=strict,
            schema_version=schema_version_str,
            bundle_id=bundle_id_str,
            issues=issues,
            total_records=0,
            unique_runs=0,
            dup_identical=0,
            dup_conflicting=0,
            state_counts={},
        )

    if len(runs) == 0:
        add_error("EMPTY_RUNS", "$.runs", "runs array must contain at least one run record.")
        return _build_report(
            strict=strict,
            schema_version=schema_version_str,
            bundle_id=bundle_id_str,
            issues=issues,
            total_records=0,
            unique_runs=0,
            dup_identical=0,
            dup_conflicting=0,
            state_counts={},
        )

    seen_runs: dict[tuple[str, str], tuple[int, str]] = {}
    run_id_to_task_id: dict[str, str] = {}
    seen_evidence: dict[str, tuple[str, str]] = {}
    state_counter: Counter[str] = Counter()
    dup_identical = 0
    dup_conflicting = 0

    for idx, run in enumerate(runs):
        rpath = f"$.runs[{idx}]"
        if not isinstance(run, dict):
            add_error("INVALID_RUN_RECORD", rpath, "Each run entry must be a JSON object.")
            continue

        for key in sorted(run.keys()):
            if key not in _RUN_ALLOWED_KEYS:
                add_warning("UNKNOWN_FIELD", f"{rpath}.{key}", f"Unexpected run field '{key}'.")

        task_id = run.get("task_id")
        run_id = run.get("run_id")
        valid_ids = True
        if not _is_non_empty_str(task_id):
            add_error("MISSING_TASK_ID", f"{rpath}.task_id", "task_id must be a non-empty string.")
            valid_ids = False
        if not _is_non_empty_str(run_id):
            add_error("MISSING_RUN_ID", f"{rpath}.run_id", "run_id must be a non-empty string.")
            valid_ids = False

        # ID immutability checks
        prev_task_id = run.get("previous_task_id")
        if prev_task_id is not None:
            if not _is_non_empty_str(prev_task_id):
                add_error("INVALID_ID", f"{rpath}.previous_task_id", "previous_task_id must be a non-empty string.")
            elif _is_non_empty_str(task_id) and prev_task_id != task_id:
                add_error(
                    "ID_MUTATION",
                    f"{rpath}.task_id",
                    f"task_id changed from '{prev_task_id}' to '{task_id}'. Task IDs are immutable.",
                )

        prev_run_id = run.get("previous_run_id")
        if prev_run_id is not None:
            if not _is_non_empty_str(prev_run_id):
                add_error("INVALID_ID", f"{rpath}.previous_run_id", "previous_run_id must be a non-empty string.")
            elif _is_non_empty_str(run_id) and prev_run_id != run_id:
                add_error(
                    "ID_MUTATION",
                    f"{rpath}.run_id",
                    f"run_id changed from '{prev_run_id}' to '{run_id}'. Run IDs are immutable.",
                )

        # Deduplication & cross-task run_id reuse checks
        is_exact_duplicate = False
        if valid_ids:
            pair = (task_id, run_id)
            canonical = _canonical_json(run)
            if run_id in run_id_to_task_id and run_id_to_task_id[run_id] != task_id:
                add_error(
                    "RUN_ID_REUSED_ACROSS_TASKS",
                    f"{rpath}.run_id",
                    f"run_id '{run_id}' is bound to both '{run_id_to_task_id[run_id]}' and '{task_id}'.",
                )
            else:
                run_id_to_task_id[run_id] = task_id

            if pair in seen_runs:
                first_idx, first_canonical = seen_runs[pair]
                if canonical == first_canonical:
                    dup_identical += 1
                    is_exact_duplicate = True
                    add_warning(
                        "DUPLICATE_IDENTICAL_RECORD",
                        rpath,
                        f"Identical duplicate of $.runs[{first_idx}] for ({task_id}, {run_id}).",
                    )
                else:
                    dup_conflicting += 1
                    add_error(
                        "DUPLICATE_CONFLICTING_RECORD",
                        rpath,
                        f"Conflicting duplicate of $.runs[{first_idx}] for ({task_id}, {run_id}).",
                    )
            else:
                seen_runs[pair] = (idx, canonical)

        state = run.get("state")
        if not isinstance(state, str) or state not in _ALLOWED_STATES:
            add_error(
                "INVALID_STATE",
                f"{rpath}.state",
                f"state must be one of {sorted(_ALLOWED_STATES)}, got {state!r}.",
            )
            state_str: str | None = None
        else:
            state_str = state
            if not is_exact_duplicate:
                state_counter[state_str] += 1
            if state_str == RunState.UNKNOWN.value:
                add_warning(
                    "UNKNOWN_STATE",
                    f"{rpath}.state",
                    "Run state is 'unknown'; completion or health cannot be inferred.",
                )

        # Outcome validation
        outcome = run.get("outcome")
        if outcome is not None:
            if not isinstance(outcome, str) or outcome not in _ALLOWED_OUTCOMES:
                add_error(
                    "INVALID_OUTCOME",
                    f"{rpath}.outcome",
                    f"outcome must be one of {sorted(_ALLOWED_OUTCOMES)}, got {outcome!r}.",
                )
                outcome_str: str | None = None
            else:
                outcome_str = outcome
        else:
            outcome_str = None

        if state_str == RunState.COMPLETED.value and outcome_str is None:
            add_error(
                "MISSING_OUTCOME",
                f"{rpath}.outcome",
                "Completed runs must declare an explicit outcome (succeeded, failed, cancelled, or skipped).",
            )
        elif state_str is not None and state_str != RunState.COMPLETED.value and outcome_str is not None:
            code = "LIVENESS_AS_SUCCESS" if outcome_str == TerminalOutcome.SUCCEEDED.value else "INCONSISTENT_PHASE"
            add_error(
                code,
                f"{rpath}.outcome",
                f"Run in non-completed state '{state_str}' cannot declare terminal outcome '{outcome_str}'.",
            )

        # Summary / blocked_reason quality checks
        summary = run.get("summary")
        if summary is not None and not isinstance(summary, str):
            add_error("INVALID_FIELD_TYPE", f"{rpath}.summary", "summary must be a string.")
        elif state_str == RunState.COMPLETED.value and (summary is None or not summary.strip()):
            add_warning("MISSING_SUMMARY", f"{rpath}.summary", "Completed runs should include a short outcome summary.")

        blocked_reason = run.get("blocked_reason")
        if blocked_reason is not None and not isinstance(blocked_reason, str):
            add_error("INVALID_FIELD_TYPE", f"{rpath}.blocked_reason", "blocked_reason must be a string.")
        elif state_str == RunState.BLOCKED.value and (blocked_reason is None or not blocked_reason.strip()):
            add_warning("MISSING_BLOCKED_REASON", f"{rpath}.blocked_reason", "Blocked runs should explain blocked_reason.")

        # Timestamps
        created_dt = _parse_timestamp(run.get("created_at"))
        if created_dt is None:
            add_error(
                "INVALID_TIMESTAMP",
                f"{rpath}.created_at",
                "created_at is required and must be a timezone-aware ISO-8601 timestamp.",
            )

        updated_dt = _parse_timestamp(run.get("updated_at"))
        if updated_dt is None:
            add_error(
                "INVALID_TIMESTAMP",
                f"{rpath}.updated_at",
                "updated_at is required and must be a timezone-aware ISO-8601 timestamp.",
            )

        started_dt: datetime | None = None
        if "started_at" in run and run["started_at"] is not None:
            started_dt = _parse_timestamp(run["started_at"])
            if started_dt is None:
                add_error(
                    "INVALID_TIMESTAMP",
                    f"{rpath}.started_at",
                    "started_at must be a timezone-aware ISO-8601 timestamp when provided.",
                )

        completed_dt: datetime | None = None
        if "completed_at" in run and run["completed_at"] is not None:
            completed_dt = _parse_timestamp(run["completed_at"])
            if completed_dt is None:
                add_error(
                    "INVALID_TIMESTAMP",
                    f"{rpath}.completed_at",
                    "completed_at must be a timezone-aware ISO-8601 timestamp when provided.",
                )

        # Phase vs lifecycle timestamp consistency
        if state_str == RunState.QUEUED.value:
            if started_dt is not None:
                add_error(
                    "INCONSISTENT_PHASE",
                    f"{rpath}.started_at",
                    "Queued run cannot have started_at set.",
                )
            if completed_dt is not None:
                add_error(
                    "INCONSISTENT_PHASE",
                    f"{rpath}.completed_at",
                    "Queued run cannot have completed_at set.",
                )
        elif state_str in (RunState.RUNNING.value, RunState.BLOCKED.value, RunState.REVIEW.value):
            if completed_dt is not None:
                add_error(
                    "INCONSISTENT_PHASE",
                    f"{rpath}.completed_at",
                    f"Run in state '{state_str}' cannot have completed_at set.",
                )
            if state_str in (RunState.RUNNING.value, RunState.REVIEW.value) and started_dt is None:
                add_error(
                    "INCONSISTENT_PHASE",
                    f"{rpath}.started_at",
                    f"Run in state '{state_str}' must include started_at.",
                )
        elif state_str == RunState.UNKNOWN.value:
            if completed_dt is not None:
                add_error(
                    "INCONSISTENT_PHASE",
                    f"{rpath}.completed_at",
                    "Run in state 'unknown' cannot have completed_at set.",
                )
        elif state_str == RunState.COMPLETED.value:
            if completed_dt is None:
                add_error(
                    "MISSING_COMPLETED_AT",
                    f"{rpath}.completed_at",
                    "Completed runs must include completed_at.",
                )
            if started_dt is None:
                add_warning(
                    "MISSING_STARTED_AT",
                    f"{rpath}.started_at",
                    "Completed runs should include started_at for duration and staleness checks.",
                )

        # Monotonic timestamp ordering
        if created_dt and updated_dt and updated_dt < created_dt:
            add_error(
                "INCONSISTENT_TIMESTAMP",
                f"{rpath}.updated_at",
                "updated_at cannot be earlier than created_at.",
            )
        if created_dt and started_dt and started_dt < created_dt:
            add_error(
                "INCONSISTENT_TIMESTAMP",
                f"{rpath}.started_at",
                "started_at cannot be earlier than created_at.",
            )
        if started_dt and updated_dt and updated_dt < started_dt:
            add_error(
                "INCONSISTENT_TIMESTAMP",
                f"{rpath}.updated_at",
                "updated_at cannot be earlier than started_at.",
            )
        if created_dt and completed_dt and completed_dt < created_dt:
            add_error(
                "INCONSISTENT_TIMESTAMP",
                f"{rpath}.completed_at",
                "completed_at cannot be earlier than created_at.",
            )
        if started_dt and completed_dt and completed_dt < started_dt:
            add_error(
                "INCONSISTENT_TIMESTAMP",
                f"{rpath}.completed_at",
                "completed_at cannot be earlier than started_at.",
            )
        if completed_dt and updated_dt and updated_dt < completed_dt:
            add_error(
                "INCONSISTENT_TIMESTAMP",
                f"{rpath}.updated_at",
                "updated_at cannot be earlier than completed_at.",
            )
        if generated_at_dt:
            for field_name, ts in (
                ("created_at", created_dt),
                ("started_at", started_dt),
                ("completed_at", completed_dt),
                ("updated_at", updated_dt),
            ):
                if ts is not None and ts > generated_at_dt:
                    add_error(
                        "FUTURE_TIMESTAMP_VS_BUNDLE",
                        f"{rpath}.{field_name}",
                        f"{field_name} is later than bundle generated_at.",
                    )

        # Liveness validation (liveness != success)
        liveness = run.get("liveness")
        if liveness is not None:
            lpath = f"{rpath}.liveness"
            if not isinstance(liveness, dict):
                add_error("INVALID_LIVENESS", lpath, "liveness must be a JSON object.")
            else:
                for key in sorted(liveness.keys()):
                    if key not in _LIVENESS_ALLOWED_KEYS:
                        add_warning("UNKNOWN_FIELD", f"{lpath}.{key}", f"Unexpected liveness field '{key}'.")

                process_alive = liveness.get("process_alive")
                if process_alive is not None and not isinstance(process_alive, bool):
                    add_error("INVALID_LIVENESS", f"{lpath}.process_alive", "process_alive must be a boolean.")
                elif state_str == RunState.COMPLETED.value and process_alive is True:
                    add_error(
                        "ALIVE_PROCESS_MARKED_COMPLETED",
                        f"{lpath}.process_alive",
                        "Completed run cannot report process_alive=true. Liveness does not prove completion.",
                    )

                exit_code = liveness.get("exit_code")
                if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
                    add_error("INVALID_LIVENESS", f"{lpath}.exit_code", "exit_code must be an integer or null.")
                elif (
                    state_str == RunState.COMPLETED.value
                    and outcome_str == TerminalOutcome.SUCCEEDED.value
                    and isinstance(exit_code, int)
                    and exit_code != 0
                ):
                    add_error(
                        "EXIT_CODE_OUTCOME_MISMATCH",
                        f"{lpath}.exit_code",
                        f"Succeeded run reports non-zero exit_code={exit_code}.",
                    )

                heartbeat_raw = liveness.get("last_heartbeat_at")
                if heartbeat_raw is not None:
                    hb_dt = _parse_timestamp(heartbeat_raw)
                    if hb_dt is None:
                        add_error(
                            "INVALID_TIMESTAMP",
                            f"{lpath}.last_heartbeat_at",
                            "last_heartbeat_at must be a timezone-aware ISO-8601 timestamp.",
                        )
                    else:
                        if created_dt and hb_dt < created_dt:
                            add_error(
                                "INCONSISTENT_TIMESTAMP",
                                f"{lpath}.last_heartbeat_at",
                                "last_heartbeat_at cannot be earlier than created_at.",
                            )
                        if completed_dt and hb_dt > completed_dt:
                            add_warning(
                                "HEARTBEAT_AFTER_COMPLETION",
                                f"{lpath}.last_heartbeat_at",
                                "last_heartbeat_at is later than completed_at.",
                            )
                        if generated_at_dt and hb_dt > generated_at_dt:
                            add_error(
                                "FUTURE_TIMESTAMP_VS_BUNDLE",
                                f"{lpath}.last_heartbeat_at",
                                "last_heartbeat_at is later than bundle generated_at.",
                            )

        # Evidence validation
        evidence = run.get("evidence")
        if evidence is None:
            evidence_list: list[Any] = []
        elif not isinstance(evidence, list):
            add_error("INVALID_EVIDENCE", f"{rpath}.evidence", "evidence must be a JSON array.")
            evidence_list = []
        else:
            evidence_list = evidence

        if state_str == RunState.COMPLETED.value and outcome_str == TerminalOutcome.SUCCEEDED.value and len(evidence_list) == 0:
            add_error(
                "MISSING_COMPLETION_EVIDENCE",
                f"{rpath}.evidence",
                "Completed run with outcome 'succeeded' must include at least one linked evidence item.",
            )
        elif state_str == RunState.COMPLETED.value and len(evidence_list) == 0:
            add_error(
                "MISSING_COMPLETION_EVIDENCE",
                f"{rpath}.evidence",
                "Completed run must include at least one linked evidence item describing its outcome.",
            )

        for e_idx, ev in enumerate(evidence_list):
            epath = f"{rpath}.evidence[{e_idx}]"
            if not isinstance(ev, dict):
                add_error("INVALID_EVIDENCE_ITEM", epath, "Each evidence item must be a JSON object.")
                continue

            for key in sorted(ev.keys()):
                if key not in _EVIDENCE_ALLOWED_KEYS:
                    add_warning("UNKNOWN_FIELD", f"{epath}.{key}", f"Unexpected evidence field '{key}'.")

            ev_id = ev.get("evidence_id")
            if not _is_non_empty_str(ev_id):
                add_error("MISSING_EVIDENCE_ID", f"{epath}.evidence_id", "evidence_id must be a non-empty string.")
            elif not is_exact_duplicate:
                ev_canon = _canonical_json(ev)
                if ev_id in seen_evidence:
                    prev_path, prev_canon = seen_evidence[ev_id]
                    if prev_canon != ev_canon:
                        add_error(
                            "DUPLICATE_CONFLICTING_EVIDENCE",
                            f"{epath}.evidence_id",
                            f"evidence_id '{ev_id}' conflicts with earlier item at {prev_path}.",
                        )
                else:
                    seen_evidence[ev_id] = (epath, ev_canon)

            ev_kind = ev.get("kind")
            if not _is_non_empty_str(ev_kind):
                add_error("MISSING_EVIDENCE_KIND", f"{epath}.kind", "kind must be a non-empty string.")

            ev_task_id = ev.get("task_id")
            if not _is_non_empty_str(ev_task_id):
                add_error("MISSING_EVIDENCE_TASK_ID", f"{epath}.task_id", "evidence.task_id must be a non-empty string.")
            elif _is_non_empty_str(task_id) and ev_task_id != task_id:
                add_error(
                    "FOREIGN_EVIDENCE",
                    f"{epath}.task_id",
                    f"Evidence task_id '{ev_task_id}' does not match parent run task_id '{task_id}'.",
                )

            ev_run_id = ev.get("run_id")
            if not _is_non_empty_str(ev_run_id):
                add_error("MISSING_EVIDENCE_RUN_ID", f"{epath}.run_id", "evidence.run_id must be a non-empty string.")
            elif _is_non_empty_str(run_id) and ev_run_id != run_id:
                add_error(
                    "FOREIGN_EVIDENCE",
                    f"{epath}.run_id",
                    f"Evidence run_id '{ev_run_id}' does not match parent run run_id '{run_id}'.",
                )

            ev_created_dt = _parse_timestamp(ev.get("created_at"))
            if ev_created_dt is None:
                add_error(
                    "INVALID_TIMESTAMP",
                    f"{epath}.created_at",
                    "evidence.created_at is required and must be a timezone-aware ISO-8601 timestamp.",
                )
            else:
                if created_dt and ev_created_dt < created_dt:
                    add_error(
                        "STALE_EVIDENCE",
                        f"{epath}.created_at",
                        "Evidence was created before the run was created.",
                    )
                elif started_dt and ev_created_dt < started_dt:
                    add_error(
                        "STALE_EVIDENCE",
                        f"{epath}.created_at",
                        "Evidence was created before the run started.",
                    )
                if completed_dt and ev_created_dt > completed_dt:
                    add_warning(
                        "POST_COMPLETION_EVIDENCE",
                        f"{epath}.created_at",
                        "Evidence timestamp is later than run completed_at.",
                    )
                if generated_at_dt and ev_created_dt > generated_at_dt:
                    add_error(
                        "FUTURE_TIMESTAMP_VS_BUNDLE",
                        f"{epath}.created_at",
                        "Evidence timestamp is later than bundle generated_at.",
                    )

            ev_sha256 = ev.get("sha256")
            if ev_sha256 is not None:
                if not isinstance(ev_sha256, str) or not _SHA256_RE.fullmatch(ev_sha256):
                    add_error(
                        "INVALID_SHA256",
                        f"{epath}.sha256",
                        "sha256 must be a 64-character hexadecimal string.",
                    )

            ev_path = ev.get("path")
            if ev_path is not None:
                if not _is_non_empty_str(ev_path):
                    add_error("INVALID_FIELD_TYPE", f"{epath}.path", "evidence.path must be a non-empty string.")
                elif _is_windows_or_posix_abs_path(ev_path):
                    add_warning(
                        "HOST_SPECIFIC_PATH",
                        f"{epath}.path",
                        "Prefer relative artifact paths in portable evidence bundles.",
                    )

            ev_label = ev.get("label")
            if ev_label is not None and not isinstance(ev_label, str):
                add_error("INVALID_FIELD_TYPE", f"{epath}.label", "evidence.label must be a string.")

    return _build_report(
        strict=strict,
        schema_version=schema_version_str,
        bundle_id=bundle_id_str,
        issues=issues,
        total_records=len(runs),
        unique_runs=len(seen_runs),
        dup_identical=dup_identical,
        dup_conflicting=dup_conflicting,
        state_counts=dict(sorted(state_counter.items())),
    )


def validate_file(
    path: str | Path,
    *,
    strict: bool = False,
    max_bytes: int | None = DEFAULT_MAX_BUNDLE_BYTES,
) -> ValidationReport:
    """Read a UTF-8 JSON bundle file from disk and validate it.

    Rejects duplicate object keys at every depth, non-standard JSON constants
    (``NaN``, ``Infinity``, ``-Infinity``), invalid UTF-8, and inputs exceeding
    ``max_bytes``.
    """
    file_path = Path(path)
    if max_bytes is not None:
        size = file_path.stat().st_size
        if size > max_bytes:
            raise ValueError(f"Input file exceeds maximum allowed size ({size} > {max_bytes} bytes).")
    raw = file_path.read_text(encoding="utf-8")
    payload = json.loads(
        raw,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_json_constant,
    )
    return validate_bundle(payload, strict=strict)
