"""Offline-first validator for AI agent task status and completion evidence."""

from .models import (
    RunState,
    Severity,
    TerminalOutcome,
    ValidationIssue,
    ValidationReport,
    ValidationSummary,
)
from .validator import SUPPORTED_SCHEMA_VERSION, validate_bundle, validate_file

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "SUPPORTED_SCHEMA_VERSION",
    "RunState",
    "Severity",
    "TerminalOutcome",
    "ValidationIssue",
    "ValidationReport",
    "ValidationSummary",
    "validate_bundle",
    "validate_file",
]
