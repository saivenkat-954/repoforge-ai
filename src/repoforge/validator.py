from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from pydantic import ValidationError

from repoforge.intelligence.file_discovery import IGNORED_DIRS, is_ignored_dir, is_within_root
from repoforge.task_generation.diversity import (
    DEFAULT_SIMILARITY_THRESHOLD,
    calculate_task_similarity,
)
from repoforge.task_generation.schemas import CodingTask

_WINDOWS_RESERVED_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    "conin$",
    "conout$",
    *(f"com{digit}" for digit in "123456789¹²³"),
    *(f"lpt{digit}" for digit in "123456789¹²³"),
}
_WINDOWS_INVALID_PATH_CHARS = frozenset('<>:"|?*')
_TARGET_SYMBOL_RE = re.compile(
    r"Target\s+(?:function|class|interface|struct|symbol)\s*:\s*`([^`]+)`"
)

VAGUE_REQUIREMENTS = {
    "make it better",
    "improve the code",
    "fix the issue",
    "update the application",
    "make changes",
    "improve functionality",
}

VAGUE_CRITERIA = {
    "it should work",
    "works correctly",
    "code should be clean",
    "functionality should work",
}


def _to_dict(task: Any) -> dict[str, Any]:
    """Convert a task model or dictionary into a dictionary."""

    if isinstance(task, CodingTask):
        dumped = task.model_dump()
        if not isinstance(dumped, dict):
            raise TypeError("Expected dictionary from CodingTask.model_dump()")
        return dumped

    if isinstance(task, dict):
        return task

    raise TypeError("Task must be a dictionary or CodingTask instance")


def _validate_repository_path(
    repository_path: str | Path,
) -> tuple[Path | None, list[str]]:
    """Resolve and validate the target repository directory."""

    try:
        repository = Path(repository_path).resolve()
    except (OSError, TypeError, ValueError) as exc:
        return None, [f"Invalid repository path: {exc}"]

    if not repository.exists():
        return None, ["Repository directory does not exist"]

    if not repository.is_dir():
        return None, ["Repository path must point to a directory"]

    return repository, []


def _has_unsafe_windows_component(part: str) -> str | None:
    """Return an error reason if a path component violates Windows filename rules."""
    if part.endswith((" ", ".")) or any(
        ord(char) < 32 or char in _WINDOWS_INVALID_PATH_CHARS for char in part
    ):
        return "Unsafe or invalid Windows path component in relevant file"
    device_stem = part.split(".", 1)[0].rstrip(" .").casefold()
    if device_stem in _WINDOWS_RESERVED_NAMES:
        return "Reserved Windows device name in relevant file"
    return None


def _validate_relevant_files(
    relevant_files: Iterable[str],
    repository: Path,
) -> list[str]:
    """Check that every referenced file exists safely inside the repository."""

    errors: list[str] = []

    for raw_path in relevant_files:
        if not isinstance(raw_path, str) or not raw_path.strip():
            errors.append("Relevant file path cannot be empty")
            continue

        stripped = raw_path.strip()
        normalized_path = stripped.replace("\\", "/")
        posix_path = PurePosixPath(normalized_path)
        windows_path = PureWindowsPath(stripped)

        if (
            posix_path.is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or not posix_path.parts
            or ".." in posix_path.parts
        ):
            errors.append(f"Unsafe relevant file path: {raw_path}")
            continue

        if any(is_ignored_dir(part, IGNORED_DIRS) for part in posix_path.parts):
            errors.append(f"Relevant file path references an ignored directory: {raw_path}")
            continue

        component_error: str | None = None
        for part in posix_path.parts:
            reason = _has_unsafe_windows_component(part)
            if reason is not None:
                component_error = f"{reason}: {raw_path}"
                break
        if component_error is not None:
            errors.append(component_error)
            continue

        try:
            cursor = repository
            symlink_or_escape = False
            for part in posix_path.parts:
                cursor = cursor / part
                if not is_within_root(cursor, repository):
                    errors.append(
                        f"Relevant file resolves outside repository or uses symlink: {raw_path}"
                    )
                    symlink_or_escape = True
                    break
            if symlink_or_escape:
                continue

            resolved_path = cursor.resolve()

            if not resolved_path.is_relative_to(repository):
                errors.append(f"Relevant file resolves outside repository: {raw_path}")
                continue

            resolved_rel = resolved_path.relative_to(repository)
            if any(is_ignored_dir(part, IGNORED_DIRS) for part in resolved_rel.parts):
                errors.append(f"Relevant file path references an ignored directory: {raw_path}")
                continue

            if not resolved_path.exists():
                errors.append(f"Relevant file does not exist: {raw_path}")
                continue

            if not resolved_path.is_file():
                errors.append(f"Relevant path is not a file: {raw_path}")

        except (OSError, ValueError, RuntimeError):
            errors.append(f"Could not safely resolve relevant file: {raw_path}")

    return errors


def _validate_task_content(
    task: CodingTask,
) -> tuple[list[str], list[str]]:
    """Check whether task instructions are specific enough to evaluate."""

    errors: list[str] = []
    warnings: list[str] = []

    for index, requirement in enumerate(
        task.requirements,
        start=1,
    ):
        normalized = requirement.strip().lower().rstrip(".")

        if len(normalized) < 12 or normalized in VAGUE_REQUIREMENTS:
            errors.append(f"Requirement {index} is too vague or too short")

    for index, criterion in enumerate(
        task.acceptance_criteria,
        start=1,
    ):
        normalized = criterion.description.strip().lower().rstrip(".")

        if len(normalized) < 15 or normalized in VAGUE_CRITERIA:
            errors.append(f"Acceptance criterion {index} is not sufficiently verifiable")

    for index, scenario in enumerate(
        task.test_scenarios,
        start=1,
    ):
        if not isinstance(scenario, str) or len(scenario.strip()) < 10:
            errors.append(f"Test scenario {index} is too short")

    if len(task.relevant_files) > 8:
        warnings.append("Task references many files; verify that every file is necessary")

    return errors, warnings


def _similarity(
    first: CodingTask,
    second: CodingTask,
) -> float:
    """Compare the complete content of two coding tasks."""
    return calculate_task_similarity(first, second)


def _extract_known_symbols(repository_context: Mapping[str, Any]) -> set[str]:
    """Collect normalized known symbol names from an optional repository context."""
    symbols: set[str] = set()

    def _add_symbol(name: Any) -> None:
        if isinstance(name, str) and name.strip():
            cleaned = name.strip().casefold()
            symbols.add(cleaned)
            if "." in cleaned:
                symbols.add(cleaned.rsplit(".", 1)[-1])

    for sym in repository_context.get("known_symbols") or []:
        _add_symbol(sym)

    for item in repository_context.get("candidate_files") or []:
        if not isinstance(item, Mapping):
            continue
        for key in ("functions", "classes", "function_details", "class_details"):
            for entry in item.get(key) or []:
                if isinstance(entry, str):
                    _add_symbol(entry)
                elif isinstance(entry, Mapping):
                    _add_symbol(entry.get("name"))
                    for method in entry.get("methods") or []:
                        if isinstance(method, str):
                            _add_symbol(method)
                        elif isinstance(method, Mapping):
                            _add_symbol(method.get("name"))

    return symbols


def _validate_symbol_grounding(
    task_data: Mapping[str, Any],
    validated_task: CodingTask,
    repository_context: Mapping[str, Any] | None,
) -> list[str]:
    """Emit warnings when an explicit target symbol is absent from repository_context."""
    if not isinstance(repository_context, Mapping):
        return []

    known_symbols = _extract_known_symbols(repository_context)
    if not known_symbols:
        return []

    target_symbol: str | None = None
    evidence = task_data.get("evidence")
    if isinstance(evidence, Mapping):
        raw_symbol = evidence.get("target_symbol")
        if isinstance(raw_symbol, str) and raw_symbol.strip():
            target_symbol = raw_symbol.strip()

    if target_symbol is None:
        match = _TARGET_SYMBOL_RE.search(validated_task.description)
        if match:
            target_symbol = match.group(1).strip()

    if not target_symbol:
        return []

    normalized = target_symbol.casefold()
    leaf = normalized.rsplit(".", 1)[-1]
    if normalized not in known_symbols and leaf not in known_symbols:
        return [
            f"Target symbol '{target_symbol}' was not found in repository_context known symbols"
        ]

    return []


def validate_task(
    task: Any,
    repository_path: str | Path,
    repository_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Independently validate one generated coding task.

    Returns a structured report containing status, errors, warnings,
    and the validated task when validation succeeds.
    """

    errors: list[str] = []
    warnings: list[str] = []

    repository, repository_errors = _validate_repository_path(repository_path)
    errors.extend(repository_errors)

    try:
        task_data = _to_dict(task)
        validated_task = CodingTask.model_validate(task_data)

    except (ValidationError, TypeError, ValueError) as exc:
        return {
            "task_id": (task.get("task_id") if isinstance(task, dict) else None),
            "passed": False,
            "status": "failed",
            "errors": errors + [f"Schema validation failed: {exc}"],
            "warnings": warnings,
            "validated_task": None,
        }

    if repository is not None:
        errors.extend(
            _validate_relevant_files(
                validated_task.relevant_files,
                repository,
            )
        )

    content_errors, content_warnings = _validate_task_content(validated_task)

    errors.extend(content_errors)
    warnings.extend(content_warnings)
    warnings.extend(_validate_symbol_grounding(task_data, validated_task, repository_context))

    passed = not errors

    return {
        "task_id": validated_task.task_id,
        "passed": passed,
        "status": "passed" if passed else "failed",
        "errors": errors,
        "warnings": warnings,
        "validated_task": (validated_task.model_dump() if passed else None),
    }


def validate_tasks(
    tasks: list[Any],
    repository_path: str | Path,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    repository_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Validate coding tasks, detect repeated IDs, and reject near-duplicates.

    The first individually valid task is retained when a later task
    duplicates it. Duplicate detection is deterministic and sequential.
    """

    if not isinstance(tasks, list):
        raise TypeError("tasks must be provided as a list")

    if (
        isinstance(similarity_threshold, bool)
        or not isinstance(similarity_threshold, (int, float))
        or not math.isfinite(similarity_threshold)
        or not 0 <= similarity_threshold <= 1
    ):
        raise ValueError("similarity_threshold must be a finite number between 0 and 1")

    reports = [
        validate_task(task, repository_path, repository_context=repository_context)
        for task in tasks
    ]

    # Stage 1: Reject repeated task IDs.
    seen_task_ids: set[str] = set()

    for report in reports:
        if not report["passed"]:
            continue

        task_id = report["task_id"]

        if task_id in seen_task_ids:
            report["passed"] = False
            report["status"] = "failed"
            report["validated_task"] = None

            report["errors"].append(f"Duplicate task_id detected: {task_id}")
        else:
            seen_task_ids.add(task_id)

    # Stage 2: Compare full task content.
    accepted_tasks: list[CodingTask] = []
    duplicate_pairs: list[dict[str, Any]] = []

    for report in reports:
        if not report["passed"]:
            continue

        current_task = CodingTask.model_validate(report["validated_task"])

        matched_duplicate = None

        for previous_task in accepted_tasks:
            score = _similarity(
                current_task,
                previous_task,
            )

            if score >= similarity_threshold:
                matched_duplicate = {
                    "task_id": current_task.task_id,
                    "similar_to": previous_task.task_id,
                    "similarity": round(score, 3),
                }
                break

        if matched_duplicate:
            duplicate_pairs.append(matched_duplicate)

            report["passed"] = False
            report["status"] = "failed"
            report["validated_task"] = None

            report["errors"].append(
                "Task is a duplicate or near-duplicate of an earlier accepted task"
            )
        else:
            accepted_tasks.append(current_task)

    # Stage 3: Calculate validation statistics.
    passed_count = sum(report["passed"] for report in reports)

    failed_count = len(reports) - passed_count

    return {
        "total_tasks": len(reports),
        "passed": passed_count,
        "failed": failed_count,
        "success_rate": (
            round(
                passed_count / len(reports) * 100,
                2,
            )
            if reports
            else 0.0
        ),
        "duplicate_pairs": duplicate_pairs,
        "all_passed": failed_count == 0,
        "results": reports,
    }
