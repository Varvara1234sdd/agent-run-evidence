"""Data models and enums for agent run evidence validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class RunState(str, Enum):
    """Supported lifecycle states for an agent task run."""

    QUEUED = "queued"
    RUNNING = "running"
    BLOCKED = "blocked"
    REVIEW = "review"
    COMPLETED = "completed"
    UNKNOWN = "unknown"


class TerminalOutcome(str, Enum):
    """Explicit outcomes permitted when a run reaches `completed`."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class Severity(str, Enum):
    """Severity of a validation finding."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class ValidationIssue:
    """Single validation finding with machine-readable code and location."""

    code: str
    severity: Severity
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "path": self.path,
            "message": self.message,
        }


@dataclass(frozen=True)
class ValidationSummary:
    """Aggregate statistics for a validated evidence bundle."""

    total_records: int
    unique_runs: int
    duplicate_identical_records: int
    duplicate_conflicting_records: int
    error_count: int
    warning_count: int
    state_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_records": self.total_records,
            "unique_runs": self.unique_runs,
            "duplicate_identical_records": self.duplicate_identical_records,
            "duplicate_conflicting_records": self.duplicate_conflicting_records,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "state_counts": dict(self.state_counts),
        }


@dataclass(frozen=True)
class ValidationReport:
    """Complete result returned by `validate_bundle` and `validate_file`."""

    valid: bool
    strict: bool
    schema_version: str | None
    bundle_id: str | None
    summary: ValidationSummary
    issues: tuple[ValidationIssue, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "strict": self.strict,
            "schema_version": self.schema_version,
            "bundle_id": self.bundle_id,
            "summary": self.summary.to_dict(),
            "issues": [issue.to_dict() for issue in self.issues],
        }
