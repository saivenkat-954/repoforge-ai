import re
from collections.abc import Mapping
from typing import Any

from repoforge.task_generation.schemas import Difficulty

COMPLEXITY_KEYWORDS = {
    "authentication",
    "authorization",
    "security",
    "concurrency",
    "migration",
    "distributed",
    "transaction",
    "caching",
    "performance",
    "rate limiting",
    "database",
}

_CATEGORY_LINE_RE = re.compile(r"^\s*Category\s*:.*$", re.IGNORECASE | re.MULTILINE)


def _non_negative_int(value: Any) -> int:
    """Return value as a non-negative int when valid, otherwise 0."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _count_from_mapping(
    source: Mapping[str, Any],
    count_key: str,
    sequence_key: str | None = None,
) -> int:
    """Extract an integer count from either an explicit count key or a sequence key."""
    if count_key in source:
        count = _non_negative_int(source.get(count_key))
        if count > 0:
            return count
    if sequence_key is not None and sequence_key in source:
        seq = source.get(sequence_key)
        if isinstance(seq, (list, tuple, set, frozenset)):
            return len(seq)
    return 0


def _extract_structural_signals(
    task: Mapping[str, Any],
    structural_context: Mapping[str, Any] | None,
) -> dict[str, int]:
    """Collect deterministic structural metrics from context, task signals, or evidence."""
    sources: list[Mapping[str, Any]] = []
    for candidate in (
        structural_context,
        task.get("structural_signals"),
        task.get("evidence"),
    ):
        if isinstance(candidate, Mapping):
            sources.append(candidate)

    metrics = {
        "line_count": 0,
        "complexity": 0,
        "parameter_count": 0,
        "nested_functions_count": 0,
        "local_dependencies_count": 0,
        "referenced_by_count": 0,
    }

    for source in sources:
        if metrics["line_count"] == 0:
            line_count = _non_negative_int(source.get("line_count"))
            if line_count == 0:
                start_line = _non_negative_int(source.get("start_line"))
                end_line = _non_negative_int(source.get("end_line"))
                if start_line > 0 and end_line >= start_line:
                    line_count = end_line - start_line + 1
            metrics["line_count"] = line_count

        if metrics["complexity"] == 0:
            metrics["complexity"] = _non_negative_int(source.get("complexity"))

        if metrics["parameter_count"] == 0:
            metrics["parameter_count"] = _count_from_mapping(
                source, "parameter_count", "parameters"
            )

        if metrics["nested_functions_count"] == 0:
            metrics["nested_functions_count"] = _count_from_mapping(
                source, "nested_functions_count", "nested_functions"
            )

        if metrics["local_dependencies_count"] == 0:
            metrics["local_dependencies_count"] = _count_from_mapping(
                source, "local_dependencies_count", "local_dependencies"
            )

        if metrics["referenced_by_count"] == 0:
            metrics["referenced_by_count"] = _non_negative_int(source.get("referenced_by_count"))

    return metrics


def assess_difficulty(
    task: Mapping[str, Any],
    structural_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Estimate coding task difficulty using explainable heuristics.

    This is a baseline heuristic, not a definitive measure
    of engineering difficulty.
    """

    relevant_files = task.get("relevant_files", [])
    requirements = task.get("requirements", [])
    acceptance_criteria = task.get("acceptance_criteria", [])
    test_scenarios = task.get("test_scenarios", [])

    description = str(task.get("description", ""))
    title = str(task.get("title", ""))

    for field_name, value in {
        "relevant_files": relevant_files,
        "requirements": requirements,
        "acceptance_criteria": acceptance_criteria,
        "test_scenarios": test_scenarios,
    }.items():
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{field_name} must be a list")

    score = 0
    reasons = []

    # Relevant source files
    file_count = len(relevant_files)

    if file_count > 1:
        points = min(file_count, 4)
        score += points
        reasons.append(f"Multiple relevant files: +{points}")

    # Functional requirements
    requirement_count = len(requirements)

    if requirement_count >= 3:
        points = min((requirement_count - 1) // 2, 2)
        score += points
        reasons.append(f"Multiple requirements: +{points}")

    # Acceptance criteria
    criteria_count = len(acceptance_criteria)

    if criteria_count >= 4:
        points = min((criteria_count - 2) // 2, 2)
        score += points
        reasons.append(f"Extensive acceptance criteria: +{points}")

    # Test scenarios
    test_count = len(test_scenarios)

    if test_count >= 4:
        points = min((test_count - 2) // 2, 2)
        score += points
        reasons.append(f"Extensive test coverage required: +{points}")

    # Engineering complexity signals (ignore metadata label lines such as "Category: security")
    cleaned_description = _CATEGORY_LINE_RE.sub("", description)
    task_text = f"{title} {cleaned_description}".lower()

    matched_keywords = sorted(keyword for keyword in COMPLEXITY_KEYWORDS if keyword in task_text)

    complexity_points = min(len(matched_keywords), 3)

    if complexity_points:
        score += complexity_points
        reasons.append(
            f"Complex engineering concepts ({', '.join(matched_keywords)}): +{complexity_points}"
        )

    # Structural calibration signals from context, structural_signals, or evidence
    structural_signals = _extract_structural_signals(task, structural_context)

    if structural_signals["line_count"] >= 100 or structural_signals["complexity"] >= 15:
        score += 2
        reasons.append("High target complexity / function length: +2")
    elif structural_signals["line_count"] >= 50 or structural_signals["complexity"] >= 8:
        score += 1
        reasons.append("Elevated target complexity / function length: +1")

    if structural_signals["parameter_count"] >= 7:
        score += 1
        reasons.append("Many target parameters: +1")

    if structural_signals["nested_functions_count"] >= 2:
        score += 1
        reasons.append("Nested functions in target: +1")

    if structural_signals["local_dependencies_count"] >= 4:
        score += 2
        reasons.append("Broad local dependency scope: +2")
    elif structural_signals["local_dependencies_count"] >= 2:
        score += 1
        reasons.append("Multiple local dependencies: +1")

    if structural_signals["referenced_by_count"] >= 5:
        score += 2
        reasons.append("High fan-in (widely referenced): +2")
    elif structural_signals["referenced_by_count"] >= 2:
        score += 1
        reasons.append("Moderate fan-in (referenced by multiple modules): +1")

    if score <= 3:
        difficulty = Difficulty.EASY
    elif score <= 7:
        difficulty = Difficulty.MEDIUM
    else:
        difficulty = Difficulty.HARD

    return {
        "difficulty": difficulty.value,
        "score": score,
        "reasons": reasons,
        "matched_complexity_keywords": matched_keywords,
        "structural_signals": structural_signals,
    }
