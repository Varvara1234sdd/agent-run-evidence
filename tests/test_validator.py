"""Unit and CLI tests for agent-run-evidence."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent_run_evidence import RunState, Severity, validate_bundle, validate_file  # noqa: E402


def _make_completed_run(**overrides):
    run = {
        "task_id": "task-1",
        "run_id": "run-1",
        "state": "completed",
        "outcome": "succeeded",
        "summary": "Completed synthetic task.",
        "created_at": "2026-01-15T10:00:00Z",
        "started_at": "2026-01-15T10:00:10Z",
        "completed_at": "2026-01-15T10:05:00Z",
        "updated_at": "2026-01-15T10:05:05Z",
        "liveness": {
            "process_alive": False,
            "last_heartbeat_at": "2026-01-15T10:04:55Z",
            "exit_code": 0,
        },
        "evidence": [
            {
                "evidence_id": "ev-1",
                "kind": "test_report",
                "task_id": "task-1",
                "run_id": "run-1",
                "label": "Synthetic test output",
                "path": "artifacts/report.json",
                "created_at": "2026-01-15T10:04:50Z",
                "sha256": "a" * 64,
            }
        ],
    }
    run.update(overrides)
    return run


def _make_bundle(runs, **overrides):
    bundle = {
        "schema_version": "1.0",
        "bundle_id": "bundle-test-1",
        "generated_at": "2026-01-15T10:10:00Z",
        "runs": runs,
    }
    bundle.update(overrides)
    return bundle


def _codes(report, severity=None):
    return {
        issue.code
        for issue in report.issues
        if severity is None or issue.severity == severity
    }


class TestValidatorCore(unittest.TestCase):
    def test_valid_completed_run(self):
        report = validate_bundle(_make_bundle([_make_completed_run()]))
        self.assertTrue(report.valid)
        self.assertEqual(report.summary.error_count, 0)
        self.assertEqual(report.summary.warning_count, 0)
        self.assertEqual(report.summary.unique_runs, 1)
        self.assertEqual(report.summary.state_counts, {"completed": 1})

    def test_valid_all_non_terminal_states(self):
        runs = [
            {
                "task_id": "t-q",
                "run_id": "r-q",
                "state": RunState.QUEUED.value,
                "created_at": "2026-01-15T10:00:00Z",
                "updated_at": "2026-01-15T10:00:05Z",
            },
            {
                "task_id": "t-run",
                "run_id": "r-run",
                "state": RunState.RUNNING.value,
                "created_at": "2026-01-15T10:00:00Z",
                "started_at": "2026-01-15T10:00:10Z",
                "updated_at": "2026-01-15T10:01:00Z",
            },
            {
                "task_id": "t-blk",
                "run_id": "r-blk",
                "state": RunState.BLOCKED.value,
                "blocked_reason": "Waiting on synthetic input",
                "created_at": "2026-01-15T10:00:00Z",
                "updated_at": "2026-01-15T10:02:00Z",
            },
            {
                "task_id": "t-rev",
                "run_id": "r-rev",
                "state": RunState.REVIEW.value,
                "created_at": "2026-01-15T10:00:00Z",
                "started_at": "2026-01-15T10:00:10Z",
                "updated_at": "2026-01-15T10:03:00Z",
            },
        ]
        report = validate_bundle(_make_bundle(runs))
        self.assertTrue(report.valid)
        self.assertEqual(report.summary.unique_runs, 4)

    def test_valid_timezone_offset_timestamp(self):
        run = _make_completed_run(
            created_at="2026-01-15T11:00:00+01:00",
            started_at="2026-01-15T11:00:10+01:00",
            completed_at="2026-01-15T11:05:00+01:00",
            updated_at="2026-01-15T11:05:05+01:00",
            liveness={
                "process_alive": False,
                "last_heartbeat_at": "2026-01-15T11:04:55+01:00",
                "exit_code": 0,
            },
            evidence=[
                {
                    "evidence_id": "ev-tz",
                    "kind": "artifact",
                    "task_id": "task-1",
                    "run_id": "run-1",
                    "created_at": "2026-01-15T11:04:50+01:00",
                }
            ],
        )
        report = validate_bundle(_make_bundle([run]))
        self.assertTrue(report.valid)

    def test_rejects_non_object_root(self):
        report = validate_bundle(["not", "an", "object"])
        self.assertFalse(report.valid)
        self.assertIn("INVALID_ROOT", _codes(report, Severity.ERROR))

    def test_rejects_unsupported_schema_version(self):
        report = validate_bundle(_make_bundle([_make_completed_run()], schema_version="2.0"))
        self.assertFalse(report.valid)
        self.assertIn("UNSUPPORTED_SCHEMA_VERSION", _codes(report, Severity.ERROR))

    def test_rejects_empty_runs_array(self):
        report = validate_bundle(_make_bundle([]))
        self.assertFalse(report.valid)
        self.assertIn("EMPTY_RUNS", _codes(report, Severity.ERROR))

    def test_rejects_fake_green_running_with_succeeded_outcome(self):
        run = {
            "task_id": "task-fg",
            "run_id": "run-fg",
            "state": "running",
            "outcome": "succeeded",
            "created_at": "2026-01-15T10:00:00Z",
            "started_at": "2026-01-15T10:00:10Z",
            "updated_at": "2026-01-15T10:01:00Z",
            "liveness": {"process_alive": True},
        }
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("LIVENESS_AS_SUCCESS", _codes(report, Severity.ERROR))

    def test_rejects_completed_with_process_alive_true(self):
        run = _make_completed_run(liveness={"process_alive": True, "exit_code": 0})
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("ALIVE_PROCESS_MARKED_COMPLETED", _codes(report, Severity.ERROR))

    def test_rejects_completed_succeeded_with_nonzero_exit_code(self):
        run = _make_completed_run(liveness={"process_alive": False, "exit_code": 2})
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("EXIT_CODE_OUTCOME_MISMATCH", _codes(report, Severity.ERROR))

    def test_rejects_completed_without_outcome(self):
        run = _make_completed_run()
        del run["outcome"]
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("MISSING_OUTCOME", _codes(report, Severity.ERROR))

    def test_rejects_completed_without_evidence(self):
        run = _make_completed_run(evidence=[])
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("MISSING_COMPLETION_EVIDENCE", _codes(report, Severity.ERROR))

    def test_rejects_completed_without_completed_at(self):
        run = _make_completed_run()
        del run["completed_at"]
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("MISSING_COMPLETED_AT", _codes(report, Severity.ERROR))

    def test_rejects_foreign_evidence_task_and_run(self):
        run = _make_completed_run(
            evidence=[
                {
                    "evidence_id": "ev-foreign",
                    "kind": "artifact",
                    "task_id": "other-task",
                    "run_id": "other-run",
                    "created_at": "2026-01-15T10:04:00Z",
                }
            ]
        )
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("FOREIGN_EVIDENCE", _codes(report, Severity.ERROR))

    def test_rejects_stale_evidence_before_start(self):
        run = _make_completed_run(
            evidence=[
                {
                    "evidence_id": "ev-stale",
                    "kind": "artifact",
                    "task_id": "task-1",
                    "run_id": "run-1",
                    "created_at": "2026-01-15T10:00:05Z",  # before started_at (10:00:10Z)
                }
            ]
        )
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("STALE_EVIDENCE", _codes(report, Severity.ERROR))

    def test_rejects_stale_evidence_before_creation(self):
        run = _make_completed_run(
            evidence=[
                {
                    "evidence_id": "ev-very-stale",
                    "kind": "artifact",
                    "task_id": "task-1",
                    "run_id": "run-1",
                    "created_at": "2026-01-14T23:00:00Z",
                }
            ]
        )
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("STALE_EVIDENCE", _codes(report, Severity.ERROR))

    def test_rejects_inconsistent_phase_queued_with_started_at(self):
        run = {
            "task_id": "task-q",
            "run_id": "run-q",
            "state": "queued",
            "created_at": "2026-01-15T10:00:00Z",
            "started_at": "2026-01-15T10:00:05Z",
            "updated_at": "2026-01-15T10:00:10Z",
        }
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("INCONSISTENT_PHASE", _codes(report, Severity.ERROR))

    def test_rejects_inconsistent_phase_running_with_completed_at(self):
        run = {
            "task_id": "task-r",
            "run_id": "run-r",
            "state": "running",
            "created_at": "2026-01-15T10:00:00Z",
            "started_at": "2026-01-15T10:00:05Z",
            "completed_at": "2026-01-15T10:01:00Z",
            "updated_at": "2026-01-15T10:01:05Z",
        }
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("INCONSISTENT_PHASE", _codes(report, Severity.ERROR))

    def test_rejects_inconsistent_timestamp_ordering(self):
        run = _make_completed_run(
            created_at="2026-01-15T10:05:00Z",
            started_at="2026-01-15T10:04:00Z",
            completed_at="2026-01-15T10:03:00Z",
            updated_at="2026-01-15T10:02:00Z",
        )
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("INCONSISTENT_TIMESTAMP", _codes(report, Severity.ERROR))

    def test_rejects_naive_timestamp_without_timezone(self):
        run = _make_completed_run(created_at="2026-01-15T10:00:00")
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("INVALID_TIMESTAMP", _codes(report, Severity.ERROR))

    def test_rejects_future_timestamp_after_bundle_generated_at(self):
        run = _make_completed_run(updated_at="2026-01-15T10:59:00Z")
        report = validate_bundle(_make_bundle([run], generated_at="2026-01-15T10:10:00Z"))
        self.assertFalse(report.valid)
        self.assertIn("FUTURE_TIMESTAMP_VS_BUNDLE", _codes(report, Severity.ERROR))

    def test_deduplicates_identical_records_with_warning(self):
        run = _make_completed_run()
        report = validate_bundle(_make_bundle([run, copy.deepcopy(run)]))
        self.assertTrue(report.valid)
        self.assertEqual(report.summary.total_records, 2)
        self.assertEqual(report.summary.unique_runs, 1)
        self.assertEqual(report.summary.duplicate_identical_records, 1)
        self.assertIn("DUPLICATE_IDENTICAL_RECORD", _codes(report, Severity.WARNING))

        strict_report = validate_bundle(_make_bundle([run, copy.deepcopy(run)]), strict=True)
        self.assertFalse(strict_report.valid)

    def test_rejects_duplicate_conflicting_records(self):
        first = _make_completed_run()
        second = _make_completed_run(outcome="failed", summary="Contradicting result.")
        report = validate_bundle(_make_bundle([first, second]))
        self.assertFalse(report.valid)
        self.assertEqual(report.summary.duplicate_conflicting_records, 1)
        self.assertIn("DUPLICATE_CONFLICTING_RECORD", _codes(report, Severity.ERROR))

    def test_rejects_id_mutation_and_cross_task_run_id_reuse(self):
        mutated = _make_completed_run(previous_task_id="task-old")
        report = validate_bundle(_make_bundle([mutated]))
        self.assertFalse(report.valid)
        self.assertIn("ID_MUTATION", _codes(report, Severity.ERROR))

        reused_a = _make_completed_run(task_id="task-a", run_id="shared-run")
        reused_b = _make_completed_run(
            task_id="task-b",
            run_id="shared-run",
            evidence=[
                {
                    "evidence_id": "ev-b",
                    "kind": "artifact",
                    "task_id": "task-b",
                    "run_id": "shared-run",
                    "created_at": "2026-01-15T10:04:50Z",
                }
            ],
        )
        report_reuse = validate_bundle(_make_bundle([reused_a, reused_b]))
        self.assertFalse(report_reuse.valid)
        self.assertIn("RUN_ID_REUSED_ACROSS_TASKS", _codes(report_reuse, Severity.ERROR))

    def test_unknown_state_warns_and_fails_in_strict_mode(self):
        run = {
            "task_id": "task-u",
            "run_id": "run-u",
            "state": "unknown",
            "created_at": "2026-01-15T10:00:00Z",
            "updated_at": "2026-01-15T10:00:10Z",
        }
        normal = validate_bundle(_make_bundle([run]))
        self.assertTrue(normal.valid)
        self.assertIn("UNKNOWN_STATE", _codes(normal, Severity.WARNING))

        strict = validate_bundle(_make_bundle([run]), strict=True)
        self.assertFalse(strict.valid)

    def test_rejects_invalid_sha256_format(self):
        run = _make_completed_run()
        run["evidence"][0]["sha256"] = "not-a-valid-sha256"
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("INVALID_SHA256", _codes(report, Severity.ERROR))

    def test_warns_on_host_specific_absolute_path(self):
        run = _make_completed_run()
        run["evidence"][0]["path"] = "/var/tmp/private-artifact.json"
        report = validate_bundle(_make_bundle([run]))
        self.assertTrue(report.valid)
        self.assertIn("HOST_SPECIFIC_PATH", _codes(report, Severity.WARNING))

    def test_rejects_duplicate_conflicting_evidence_id(self):
        run_a = _make_completed_run(task_id="task-a", run_id="run-a")
        run_a["evidence"][0]["task_id"] = "task-a"
        run_a["evidence"][0]["run_id"] = "run-a"
        run_b = _make_completed_run(task_id="task-b", run_id="run-b")
        run_b["evidence"][0]["task_id"] = "task-b"
        run_b["evidence"][0]["run_id"] = "run-b"
        report = validate_bundle(_make_bundle([run_a, run_b]))
        self.assertFalse(report.valid)
        self.assertIn("DUPLICATE_CONFLICTING_EVIDENCE", _codes(report, Severity.ERROR))


class TestExamplesAndCLI(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = None
        return subprocess.run(
            [sys.executable, "-m", "agent_run_evidence", *args],
            cwd=str(ROOT),
            env={**dict(__import__("os").environ), "PYTHONPATH": str(SRC)},
            text=True,
            capture_output=True,
            check=False,
        )

    def test_bundled_examples_match_expected_validity(self):
        examples = ROOT / "examples"
        self.assertTrue(validate_file(examples / "valid_completed_run.json").valid)
        self.assertTrue(validate_file(examples / "valid_in_progress_run.json").valid)
        self.assertFalse(validate_file(examples / "invalid_fake_green.json").valid)
        self.assertFalse(validate_file(examples / "invalid_stale_artifact.json").valid)
        self.assertFalse(validate_file(examples / "invalid_foreign_artifact.json").valid)
        self.assertFalse(validate_file(examples / "invalid_duplicate_conflict.json").valid)

    def test_cli_json_output_and_exit_codes(self):
        ok_proc = self._run_cli("validate", str(ROOT / "examples" / "valid_completed_run.json"), "--format", "json")
        self.assertEqual(ok_proc.returncode, 0)
        ok_payload = json.loads(ok_proc.stdout)
        self.assertTrue(ok_payload["valid"])
        self.assertEqual(ok_payload["summary"]["error_count"], 0)

        bad_proc = self._run_cli("validate", str(ROOT / "examples" / "invalid_fake_green.json"), "--format", "json")
        self.assertEqual(bad_proc.returncode, 1)
        bad_payload = json.loads(bad_proc.stdout)
        self.assertFalse(bad_payload["valid"])
        self.assertGreater(bad_payload["summary"]["error_count"], 0)

    def test_cli_missing_file_and_malformed_json_exit_2(self):
        missing = self._run_cli("validate", str(ROOT / "examples" / "does_not_exist.json"))
        self.assertEqual(missing.returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            bad_json = Path(tmp) / "broken.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            proc = self._run_cli("validate", str(bad_json), "--format", "json")
            self.assertEqual(proc.returncode, 2)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["error"], "JSON_DECODE_ERROR")

    def test_cli_text_output(self):
        proc = self._run_cli("validate", str(ROOT / "examples" / "valid_completed_run.json"))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Status: VALID", proc.stdout)
        self.assertIn("Schema: 1.0", proc.stdout)


class TestDefectRegressions(unittest.TestCase):
    def _run_cli(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "agent_run_evidence", *args],
            cwd=str(cwd or ROOT),
            env={**dict(__import__("os").environ), "PYTHONPATH": str(SRC)},
            text=True,
            capture_output=True,
            check=False,
        )

    def test_rejects_duplicate_json_keys_at_every_depth(self):
        cases = {
            "top_level": '{"schema_version":"1.0","schema_version":"1.0","runs":[]}',
            "run_state": (
                '{"schema_version":"1.0","runs":[{"task_id":"t","run_id":"r",'
                '"state":"running","state":"completed","outcome":"failed","outcome":"succeeded",'
                '"created_at":"2026-01-15T10:00:00Z","updated_at":"2026-01-15T10:01:00Z"}]}'
            ),
            "nested_unknown": (
                '{"schema_version":"1.0","meta":{"a":1,"nested":{"k":1,"k":2}},'
                '"runs":[{"task_id":"t","run_id":"r","state":"queued",'
                '"created_at":"2026-01-15T10:00:00Z","updated_at":"2026-01-15T10:00:05Z"}]}'
            ),
            "evidence_level": (
                '{"schema_version":"1.0","runs":[{"task_id":"t","run_id":"r",'
                '"state":"completed","outcome":"succeeded",'
                '"created_at":"2026-01-15T10:00:00Z","started_at":"2026-01-15T10:00:05Z",'
                '"completed_at":"2026-01-15T10:01:00Z","updated_at":"2026-01-15T10:01:00Z",'
                '"evidence":[{"evidence_id":"e1","kind":"k","task_id":"t","run_id":"r",'
                '"created_at":"2026-01-15T10:00:30Z","sha256":"bad","sha256":"' + ("a" * 64) + '"}]}]}'
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, raw in cases.items():
                with self.subTest(case=name):
                    path = Path(tmp) / f"{name}.json"
                    path.write_text(raw, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        validate_file(path)
                    proc = self._run_cli("validate", str(path), "--format", "json")
                    self.assertEqual(proc.returncode, 2)
                    self.assertNotIn("Traceback", proc.stderr)
                    payload = json.loads(proc.stdout)
                    self.assertEqual(payload["error"], "INVALID_INPUT")
                    self.assertIn("Duplicate JSON object key", payload["message"])

    def test_rejects_non_standard_json_constants(self):
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                raw = (
                    '{"schema_version":"1.0","extra":' + constant + ',"runs":[{"task_id":"t","run_id":"r",'
                    '"state":"queued","created_at":"2026-01-15T10:00:00Z",'
                    '"updated_at":"2026-01-15T10:00:05Z"}]}'
                )
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "const.json"
                    path.write_text(raw, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        validate_file(path)
                    proc = self._run_cli("validate", str(path), "--format", "json")
                    self.assertEqual(proc.returncode, 2)
                    self.assertNotIn("Traceback", proc.stderr)
                    payload = json.loads(proc.stdout)
                    self.assertEqual(payload["error"], "INVALID_INPUT")
                    self.assertIn("Non-standard JSON constant", payload["message"])

    def test_rejects_sha256_trailing_newline(self):
        run = _make_completed_run()
        run["evidence"][0]["sha256"] = ("a" * 64) + "\n"
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("INVALID_SHA256", _codes(report, Severity.ERROR))

        run_crlf = _make_completed_run()
        run_crlf["evidence"][0]["sha256"] = ("a" * 64) + "\r\n"
        report_crlf = validate_bundle(_make_bundle([run_crlf]))
        self.assertFalse(report_crlf.valid)
        self.assertIn("INVALID_SHA256", _codes(report_crlf, Severity.ERROR))

    def test_invalid_utf8_clean_cli_exit_2_no_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad_utf8.json"
            bad.write_bytes(b"\xff\xfe\x00\x01")

            proc_json = self._run_cli("validate", str(bad), "--format", "json")
            self.assertEqual(proc_json.returncode, 2)
            self.assertNotIn("Traceback", proc_json.stderr)
            payload = json.loads(proc_json.stdout)
            self.assertEqual(payload["error"], "INVALID_ENCODING")

            proc_text = self._run_cli("validate", str(bad))
            self.assertEqual(proc_text.returncode, 2)
            self.assertNotIn("Traceback", proc_text.stderr)
            self.assertIn("not valid UTF-8", proc_text.stderr)

    def test_rejects_unknown_state_with_completed_at(self):
        run = {
            "task_id": "task-u",
            "run_id": "run-u",
            "state": "unknown",
            "created_at": "2026-01-15T10:00:00Z",
            "completed_at": "2026-01-15T10:01:00Z",
            "updated_at": "2026-01-15T10:01:05Z",
        }
        report = validate_bundle(_make_bundle([run]))
        self.assertFalse(report.valid)
        self.assertIn("INCONSISTENT_PHASE", _codes(report, Severity.ERROR))
        self.assertIn("UNKNOWN_STATE", _codes(report, Severity.WARNING))

    def test_deeply_nested_json_handled_predictably(self):
        depth = 5000
        raw = ("[" * depth) + "0" + ("]" * depth)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "deep.json"
            path.write_text(raw, encoding="utf-8")
            proc = self._run_cli("validate", str(path), "--format", "json")
            self.assertIn(proc.returncode, (1, 2))
            self.assertNotIn("Traceback", proc.stderr)
            payload = json.loads(proc.stdout)
            if proc.returncode == 2:
                self.assertEqual(payload["error"], "MAX_DEPTH_EXCEEDED")
            else:
                self.assertFalse(payload["valid"])

    def test_max_bytes_limit_rejected_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "valid.json"
            content = json.dumps(_make_bundle([_make_completed_run()]))
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_file(path, max_bytes=16)

    def test_schema_alignment_metadata(self):
        schema = json.loads((ROOT / "examples" / "schema.json").read_text(encoding="utf-8"))
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["bundle_id"]["pattern"], r"\S")
        run_def = schema["$defs"]["run"]
        for field_name in ("task_id", "run_id", "previous_task_id", "previous_run_id"):
            self.assertEqual(run_def["properties"][field_name]["pattern"], r"\S")
        self.assertIn("allOf", run_def)
        rule = run_def["allOf"][0]
        self.assertEqual(rule["then"]["required"], ["outcome", "completed_at", "evidence"])
        self.assertEqual(rule["then"]["properties"]["evidence"]["minItems"], 1)

    def test_cli_runs_from_clean_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_cli(
                "validate",
                str(ROOT / "examples" / "valid_completed_run.json"),
                cwd=Path(tmp),
            )
            self.assertEqual(proc.returncode, 0)
            self.assertIn("Status: VALID", proc.stdout)


if __name__ == "__main__":
    unittest.main()
