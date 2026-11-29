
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


def assess_difficulty(task: Mapping[str, Any]) -> dict[str, Any]:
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

    # Engineering complexity signals
    task_text = f"{title} {description}".lower()

    matched_keywords = sorted(
        keyword
        for keyword in COMPLEXITY_KEYWORDS
        if keyword in task_text
    )

    complexity_points = min(len(matched_keywords), 3)

    if complexity_points:
        score += complexity_points
        reasons.append(
            f"Complex engineering concepts "
            f"({', '.join(matched_keywords)}): +{complexity_points}"
        )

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
    }
