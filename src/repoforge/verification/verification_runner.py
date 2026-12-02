"""Orchestration of independent static and sandboxed behavioral verification."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from repoforge.analyzer import analyze_repository
from repoforge.intelligence.file_discovery import is_symlink_or_junction, is_within_root
from repoforge.validator import validate_tasks
from repoforge.verification.models import (
    BehavioralStatus,
    ExecutionResult,
    SandboxStatus,
    StageStatus,
    TaskVerificationResult,
    TestDiscoveryStatus,
    VerificationReport,
    VerificationStatus,
)
from repoforge.verification.sandbox import DockerSandboxProvider, SandboxProvider
from repoforge.verification.test_discovery import discover_tests


def _load_tasks_from_file(task_file: str | Path) -> list[dict[str, Any]]:
    path = Path(task_file).resolve()
    if not path.is_file():
        raise ValueError(f"Task file does not exist: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        if "generation" in data and isinstance(data["generation"], dict):
            verified_tasks = data["generation"].get("verified_tasks")
            if isinstance(verified_tasks, list):
                verified_items = [item for item in verified_tasks if isinstance(item, dict)]
                if verified_items:
                    return verified_items
            tasks = data["generation"].get("tasks", [])
            if isinstance(tasks, list):
                return [item for item in tasks if isinstance(item, dict)]
        if "tasks" in data and isinstance(data["tasks"], list):
            return [item for item in data["tasks"] if isinstance(item, dict)]
        return [data]
    raise ValueError("Task file must contain a task object, list of tasks, or RepoForge report.")


def _check_symlink_escape(relevant_files: list[str], repository: Path) -> list[str]:
    errors: list[str] = []
    for raw_path in relevant_files:
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        posix_path = PurePosixPath(raw_path.strip().replace("\\", "/"))
        if posix_path.is_absolute() or ".." in posix_path.parts:
            continue
        current = repository
        for part in posix_path.parts:
            current = current / part
            if is_symlink_or_junction(current):
                try:
                    resolved = current.resolve()
                    if not resolved.is_relative_to(repository):
                        errors.append(
                            "Symlink or junction in relevant_files escapes repository boundary: "
                            f"{raw_path}"
                        )
                except OSError:
                    errors.append(f"Could not resolve link safely: {raw_path}")
                break
            if current.exists() and not is_within_root(current, repository):
                errors.append(f"Path in relevant_files escapes repository boundary: {raw_path}")
                break
    return errors


def _resolve_task_symbols(
    task: dict[str, Any],
    code_analysis: list[dict[str, Any]],
) -> tuple[StageStatus, list[str], list[str]]:
    evidence = task.get("evidence")
    target_symbol = evidence.get("target_symbol") if isinstance(evidence, dict) else None
    if not isinstance(target_symbol, str) or not target_symbol.strip():
        return StageStatus.SKIPPED, [], []

    relevant = {
        str(p).replace("\\", "/") for p in task.get("relevant_files", []) if isinstance(p, str)
    }
    for file_record in code_analysis:
        file_path = str(file_record.get("path", "")).replace("\\", "/")
        if relevant and file_path not in relevant:
            continue
        symbol_names: set[str] = set()
        for key in ("functions", "classes", "interfaces", "structs"):
            for item in file_record.get(key, []):
                if isinstance(item, dict) and item.get("name"):
                    symbol_names.add(str(item["name"]))
                elif isinstance(item, str):
                    symbol_names.add(item)
        for func in file_record.get("functions", []):
            if isinstance(func, dict):
                for nested in func.get("nested_functions", []):
                    if isinstance(nested, dict) and nested.get("name"):
                        symbol_names.add(str(nested["name"]))
                    elif isinstance(nested, str) and nested:
                        symbol_names.add(nested)
        for cls in file_record.get("classes", []):
            if not isinstance(cls, dict):
                continue
            for method_name in cls.get("methods", []):
                if isinstance(method_name, str) and method_name:
                    symbol_names.add(method_name)
            for method in cls.get("method_details", []):
                if isinstance(method, dict):
                    if method.get("name"):
                        symbol_names.add(str(method["name"]))
                    for nested in method.get("nested_functions", []):
                        if isinstance(nested, dict) and nested.get("name"):
                            symbol_names.add(str(nested["name"]))
                        elif isinstance(nested, str) and nested:
                            symbol_names.add(nested)
        if target_symbol in symbol_names:
            return StageStatus.PASSED, [target_symbol], []

    return StageStatus.FAILED, [], [target_symbol]


def verify_repository(
    repository_path: str | Path,
    task_file: str | Path | None = None,
    execute: bool = True,
    timeout_seconds: int = 60,
    sandbox_provider: SandboxProvider | None = None,
) -> VerificationReport:
    """
    Run independent multi-layer verification on a repository and optional tasks.
    """
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, int)
        or timeout_seconds < 1
    ):
        raise ValueError("timeout_seconds must be a positive integer")

    root = Path(repository_path).resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Invalid repository directory: {root}")

    verification_id = f"verify-{uuid4().hex[:8]}"
    timestamp_utc = datetime.now(UTC).isoformat()
    warnings: list[str] = []
    limitations: list[str] = [
        (
            "Generated coding tasks contain natural-language acceptance criteria rather than "
            "executable task-specific test suites; baseline repository tests do not prove "
            "task-level semantic correctness."
        )
    ]
    failure_details: list[str] = []

    # Layer A & B: Schema + Repository Evidence Validation
    task_results: list[TaskVerificationResult] = []
    schema_valid: bool | None = None
    evidence_valid: bool | None = None
    primary_task_id: str | None = None

    if task_file is not None:
        tasks = _load_tasks_from_file(task_file)
        if not tasks:
            raise ValueError("No tasks found in the provided task file.")

        if len(tasks) == 1:
            primary_task_id = tasks[0].get("task_id")

        intelligence = analyze_repository(root)
        code_analysis = intelligence.get("code_analysis", [])
        batch_validation = validate_tasks(tasks, root)
        validation_results = batch_validation.get("results", [])

        all_schema_ok = True
        all_evidence_ok = True

        for raw_task, val_report in zip(tasks, validation_results, strict=True):
            tid = str(raw_task.get("task_id") or "unknown")
            errors = list(val_report.get("errors", []))
            task_warnings = list(val_report.get("warnings", []))

            rel_files = raw_task.get("relevant_files", [])
            if isinstance(rel_files, list):
                symlink_errors = _check_symlink_escape(rel_files, root)
                errors.extend(symlink_errors)

            is_schema_ok = not any("Schema validation failed" in e for e in errors)
            sym_status, resolved_syms, unresolved_syms = _resolve_task_symbols(
                raw_task, code_analysis
            )
            if sym_status == StageStatus.FAILED:
                missing_syms = ", ".join(unresolved_syms)
                errors.append(
                    f"Target symbol(s) could not be resolved in repository: {missing_syms}"
                )

            is_evidence_ok = is_schema_ok and len(errors) == 0
            if not is_schema_ok:
                all_schema_ok = False
            if not is_evidence_ok:
                all_evidence_ok = False
                failure_details.extend(f"[{tid}] {err}" for err in errors)

            task_results.append(
                TaskVerificationResult(
                    task_id=tid,
                    title=raw_task.get("title"),
                    schema_valid=is_schema_ok,
                    evidence_valid=is_evidence_ok,
                    symbol_resolution_status=sym_status,
                    resolved_symbols=resolved_syms,
                    unresolved_symbols=unresolved_syms,
                    errors=errors,
                    warnings=task_warnings,
                    behavioral_verification_status=BehavioralStatus.REQUIRES_HUMAN_REVIEW,
                    requires_human_review=True,
                )
            )

        schema_valid = all_schema_ok
        evidence_valid = all_evidence_ok

    # Layer C: Test Discovery
    discovery = discover_tests(root)
    warnings.extend(discovery.warnings)
    limitations.extend(discovery.limitations)

    # Layer D: Isolated Behavioral Execution
    provider = sandbox_provider or DockerSandboxProvider()
    execution_results: list[ExecutionResult] = []
    executed_commands = []

    if not execute:
        sandbox_status = SandboxStatus.SKIPPED
        execution_status = StageStatus.SKIPPED
        behavioral_status = BehavioralStatus.NOT_EXECUTED
    elif discovery.status == TestDiscoveryStatus.UNSUPPORTED:
        sandbox_status = (
            SandboxStatus.AVAILABLE if provider.is_available() else SandboxStatus.UNAVAILABLE
        )
        execution_status = StageStatus.UNSUPPORTED
        behavioral_status = BehavioralStatus.UNSUPPORTED
    elif discovery.status == TestDiscoveryStatus.ERROR:
        sandbox_status = (
            SandboxStatus.AVAILABLE if provider.is_available() else SandboxStatus.UNAVAILABLE
        )
        execution_status = StageStatus.ERROR
        behavioral_status = BehavioralStatus.NOT_EXECUTED
    elif discovery.status != TestDiscoveryStatus.FOUND:
        sandbox_status = (
            SandboxStatus.AVAILABLE if provider.is_available() else SandboxStatus.UNAVAILABLE
        )
        execution_status = StageStatus.SKIPPED
        behavioral_status = BehavioralStatus.NOT_EXECUTED
    elif not provider.is_available():
        sandbox_status = SandboxStatus.UNAVAILABLE
        execution_status = StageStatus.SKIPPED
        behavioral_status = BehavioralStatus.NOT_EXECUTED
        warnings.append("Docker sandbox is unavailable; isolated test execution was skipped.")
    else:
        sandbox_status = SandboxStatus.AVAILABLE
        for cmd in discovery.approved_commands:
            exec_res = provider.execute(root, cmd, timeout_seconds=timeout_seconds)
            execution_results.append(exec_res)
            executed_commands.append(cmd)
            failure_details.extend(exec_res.failure_details)

        if not execution_results:
            execution_status = StageStatus.SKIPPED
            behavioral_status = BehavioralStatus.NOT_EXECUTED
        elif any(r.execution_status == StageStatus.FAILED for r in execution_results):
            execution_status = StageStatus.FAILED
            behavioral_status = BehavioralStatus.BASELINE_TESTS_FAILED
        elif any(r.execution_status == StageStatus.ERROR for r in execution_results):
            execution_status = StageStatus.ERROR
            behavioral_status = BehavioralStatus.NOT_EXECUTED
        elif any(r.execution_status == StageStatus.BLOCKED for r in execution_results):
            execution_status = StageStatus.BLOCKED
            behavioral_status = BehavioralStatus.NOT_EXECUTED
        elif any(r.execution_status == StageStatus.UNSUPPORTED for r in execution_results):
            execution_status = StageStatus.UNSUPPORTED
            behavioral_status = BehavioralStatus.UNSUPPORTED
        elif any(r.execution_status == StageStatus.SKIPPED for r in execution_results):
            execution_status = StageStatus.SKIPPED
            behavioral_status = BehavioralStatus.NOT_EXECUTED
            warnings.append("Sandbox execution skipped because required dependencies are missing.")
        elif all(r.execution_status == StageStatus.PASSED for r in execution_results):
            execution_status = StageStatus.PASSED
            behavioral_status = (
                BehavioralStatus.REQUIRES_HUMAN_REVIEW
                if task_results
                else BehavioralStatus.BASELINE_TESTS_PASSED
            )
        else:
            execution_status = StageStatus.ERROR
            behavioral_status = BehavioralStatus.NOT_EXECUTED

    # Aggregate execution summaries — use the first result whose status matches
    # the aggregate execution_status, so BLOCKED/ERROR/SKIPPED/UNSUPPORTED exit
    # codes are taken from the first causal result, not the last.
    if execution_status == StageStatus.FAILED:
        first_failed = next(
            (r for r in execution_results if r.execution_status == StageStatus.FAILED),
            None,
        )
        last_exit_code = first_failed.exit_code if first_failed is not None else None
    elif execution_status in {
        StageStatus.ERROR,
        StageStatus.BLOCKED,
        StageStatus.SKIPPED,
        StageStatus.UNSUPPORTED,
    }:
        first_relevant = next(
            (r for r in execution_results if r.execution_status == execution_status),
            None,
        )
        last_exit_code = first_relevant.exit_code if first_relevant is not None else None
    else:
        last_exit_code = execution_results[-1].exit_code if execution_results else None
    total_exec_duration = (
        round(sum(r.duration_seconds or 0.0 for r in execution_results), 4)
        if execution_results
        else None
    )
    stdout_summary = "\n".join(r.stdout_summary for r in execution_results if r.stdout_summary)
    stderr_summary = "\n".join(r.stderr_summary for r in execution_results if r.stderr_summary)

    # Layer E: Overall Verification Status (never imply skipped/blocked passed)
    if schema_valid is False or evidence_valid is False or execution_status == StageStatus.FAILED:
        overall_status = VerificationStatus.FAILED
    elif execution_status == StageStatus.ERROR:
        overall_status = VerificationStatus.ERROR
    elif execution_status == StageStatus.BLOCKED:
        overall_status = VerificationStatus.BLOCKED
    elif execution_status in {StageStatus.SKIPPED, StageStatus.UNSUPPORTED}:
        overall_status = (
            VerificationStatus.REQUIRES_HUMAN_REVIEW if task_results else VerificationStatus.SKIPPED
        )
    elif task_results:
        overall_status = VerificationStatus.REQUIRES_HUMAN_REVIEW
    else:
        overall_status = VerificationStatus.PASSED

    return VerificationReport(
        verification_id=verification_id,
        repository_identifier=root.name,
        task_id=primary_task_id,
        timestamp_utc=timestamp_utc,
        verification_status=overall_status,
        schema_valid=schema_valid,
        evidence_valid=evidence_valid,
        test_discovery_status=discovery.status,
        sandbox_status=sandbox_status,
        execution_status=execution_status,
        behavioral_verification_status=behavioral_status,
        discovered_test_frameworks=discovery.discovered_frameworks,
        approved_commands=discovery.approved_commands,
        executed_commands=executed_commands,
        execution_results=execution_results,
        task_results=task_results,
        exit_code=last_exit_code,
        duration_seconds=total_exec_duration,
        stdout_summary=stdout_summary,
        stderr_summary=stderr_summary,
        failure_details=failure_details,
        warnings=warnings,
        limitations=limitations,
        requires_human_review=True,
        metadata={
            "execute_requested": execute,
            "timeout_seconds": timeout_seconds,
            "tasks_checked": len(task_results),
        },
    )
