from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable

from pydantic import ValidationError

from repoforge.task_generation.schemas import CodingTask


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
        return task.model_dump()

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


def _validate_relevant_files(
    relevant_files: Iterable[str],
    repository: Path,
) -> list[str]:
    """Check that every referenced file exists inside the repository."""
    errors: list[str] = []

    for raw_path in relevant_files:
        if not isinstance(raw_path, str) or not raw_path.strip():
            errors.append("Relevant file path cannot be empty")
            continue

        normalized_path = raw_path.strip().replace("\\", "/")
        posix_path = PurePosixPath(normalized_path)
        windows_path = PureWindowsPath(raw_path.strip())

        if (
            posix_path.is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or ".." in posix_path.parts
        ):
            errors.append(f"Unsafe relevant file path: {raw_path}")
            continue

        try:
            resolved_path = (repository / Path(*posix_path.parts)).resolve()

            if not resolved_path.is_relative_to(repository):
                errors.append(
                    f"Relevant file resolves outside repository: {raw_path}"
                )
                continue

            if not resolved_path.exists():
                errors.append(f"Relevant file does not exist: {raw_path}")
                continue

            if not resolved_path.is_file():
                errors.append(f"Relevant path is not a file: {raw_path}")

        except (OSError, ValueError, RuntimeError):
            errors.append(f"Could not safely resolve relevant file: {raw_path}")

    return errors


def _validate_task_content(task: CodingTask) -> tuple[list[str], list[str]]:
    """Check whether task instructions are specific enough to evaluate."""
    errors: list[str] = []
    warnings: list[str] = []

    for index, requirement in enumerate(task.requirements, start=1):
        normalized = requirement.strip().lower().rstrip(".")

        if len(normalized) < 12 or normalized in VAGUE_REQUIREMENTS:
            errors.append(
                f"Requirement {index} is too vague or too short"
            )

    for index, criterion in enumerate(task.acceptance_criteria, start=1):
        normalized = criterion.description.strip().lower().rstrip(".")

        if len(normalized) < 15 or normalized in VAGUE_CRITERIA:
            errors.append(
                f"Acceptance criterion {index} is not sufficiently verifiable"
            )

    for index, scenario in enumerate(task.test_scenarios, start=1):
        if not isinstance(scenario, str) or len(scenario.strip()) < 10:
            errors.append(f"Test scenario {index} is too short")

    if len(task.relevant_files) > 8:
        warnings.append(
            "Task references many files; verify that every file is necessary"
        )

    return errors, warnings


def _similarity(first: Any, second: Any) -> float:
    """Calculate textual similarity between two tasks."""
    first_text = f"{first.title} {first.description}".lower()
    second_text = f"{second.title} {second.description}".lower()

    return SequenceMatcher(None, first_text, second_text).ratio()


def validate_task(
    task: Any,
    repository_path: str | Path,
) -> dict[str, Any]:
    """
    Independently validate one generated coding task.

    Returns a structured report containing status, errors, warnings,
    and the validated task when schema validation succeeds.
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
            "task_id": task.get("task_id") if isinstance(task, dict) else None,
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

    passed = not errors

    return {
        "task_id": validated_task.task_id,
        "passed": passed,
        "status": "passed" if passed else "failed",
        "errors": errors,
        "warnings": warnings,
        "validated_task": (
            validated_task.model_dump() if passed else None
        ),
    }


def validate_tasks(
    tasks: list[Any],
    repository_path: str | Path,
    similarity_threshold: float = 0.82,
) -> dict[str, Any]:
    """
    Validate a collection of coding tasks and detect near-duplicates.

    Duplicate checks are performed only between tasks that pass
    individual validation.
    """
    if not isinstance(tasks, list):
        raise TypeError("tasks must be provided as a list")

    if not 0 <= similarity_threshold <= 1:
        raise ValueError("similarity_threshold must be between 0 and 1")

    reports = [
        validate_task(task, repository_path)
        for task in tasks
    ]

    valid_tasks: list[CodingTask] = []

    for report in reports:
        if report["passed"]:
            valid_tasks.append(CodingTask.model_validate(report["validated_task"]))

    duplicate_pairs: list[dict[str, Any]] = []

    for index, current_task in enumerate(valid_tasks):
        for previous_task in valid_tasks[:index]:
            score = _similarity(current_task, previous_task)

            if score >= similarity_threshold:
                duplicate_pairs.append(
                    {
                        "task_id": current_task.task_id,
                        "similar_to": previous_task.task_id,
                        "similarity": round(score, 3),
                    }
                )

    duplicate_ids = {
        pair["task_id"]
        for pair in duplicate_pairs
    }

    duplicate_ids.update(
        pair["similar_to"]
        for pair in duplicate_pairs
    )

    for report in reports:
        if report["task_id"] in duplicate_ids:
            report["passed"] = False
            report["status"] = "failed"
            report["validated_task"] = None
            report["errors"].append(
                "Task is a duplicate or near-duplicate of another task"
            )

    passed_count = sum(report["passed"] for report in reports)
    failed_count = len(reports) - passed_count

    return {
        "total_tasks": len(reports),
        "passed": passed_count,
        "failed": failed_count,
        "success_rate": round(
            passed_count / len(reports) * 100, 2
        ) if reports else 0.0,
        "duplicate_pairs": duplicate_pairs,
        "all_passed": failed_count == 0,
        "results": reports,
    }