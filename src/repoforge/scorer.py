"""Quality scoring for generated RepoForge coding tasks."""

import re
from collections import Counter
from statistics import mean
from typing import Any, Iterable

from repoforge.task_generation.difficulty import assess_difficulty
from repoforge.task_generation.diversity import (
    calculate_task_similarity,
    categorize_task,
)


WEIGHTS = {
    "instruction_clarity": 25,
    "repository_relevance": 25,
    "acceptance_criteria": 20,
    "testability": 15,
    "difficulty_calibration": 10,
    "task_completeness": 5,
}

VAGUE_TERMS = {
    "good", "proper", "better", "appropriate", "improve",
    "handle", "various", "etc", "some", "efficient",
}

BOILERPLATE_PHRASES = (
    "meaningful extension",
    "existing functionality",
    "unintended behavior",
    "make it better",
    "improve functionality",
    "representative input",
)

GRADES = [
    (90, "excellent"),
    (80, "good"),
    (70, "fair"),
    (60, "needs_improvement"),
    (0, "poor"),
]


def _to_dict(task: Any) -> dict:
    """Convert supported task objects into dictionaries."""
    if hasattr(task, "model_dump"):
        return task.model_dump()

    if isinstance(task, dict):
        return task

    raise TypeError("Task must be a dictionary or Pydantic model.")


def _text(value: Any) -> str:
    """Normalize values into searchable text."""
    if value is None:
        return ""

    if hasattr(value, "value"):
        return str(value.value)

    if isinstance(value, dict):
        return " ".join(str(item) for item in value.values())

    if isinstance(value, list):
        return " ".join(_text(item) for item in value)

    return str(value)


def _items(task: dict, key: str) -> list:
    value = task.get(key, [])
    return value if isinstance(value, list) else []


def _grade(score: float) -> str:
    for threshold, grade in GRADES:
        if score >= threshold:
            return grade
    return "poor"


def _score_clarity(task: dict) -> tuple[int, list[str]]:
    title = _text(task.get("title")).strip()
    description = _text(task.get("description")).strip()
    requirements = _items(task, "requirements")

    score = 100
    feedback = []

    if len(title) < 15:
        score -= 20
        feedback.append("Make the task title more descriptive.")

    if len(description) < 80:
        score -= 25
        feedback.append("Expand the description with context and expected behavior.")

    if len(requirements) < 2:
        score -= 15
        feedback.append("Add more specific implementation requirements.")

    combined = " ".join(
        [title, description] + [_text(item) for item in requirements]
    ).lower()

    vague_found = sorted(
        term
        for term in VAGUE_TERMS
        if re.search(rf"\b{re.escape(term)}\b", combined)
    )

    if vague_found:
        score -= min(30, len(vague_found) * 5)
        feedback.append(
            "Replace vague wording: " + ", ".join(vague_found)
        )

    boilerplate_found = [
        phrase for phrase in BOILERPLATE_PHRASES
        if phrase in combined
    ]
    if boilerplate_found:
        score -= min(15, len(boilerplate_found) * 5)
        feedback.append(
            "Replace generic boilerplate with repository-specific details."
        )

    normalized_reqs = [
        _text(item).strip().lower()
        for item in requirements
        if _text(item).strip()
    ]
    if len(normalized_reqs) != len(set(normalized_reqs)):
        score -= 10
        feedback.append("Remove duplicate implementation requirements.")

    has_symbol_or_file_ref = bool(
        re.search(
            r"`[^`]+`|\b[\w./-]+\.(?:py|js|jsx|ts|tsx|go|java|c|cpp|cc|cxx|hpp)\b",
            f"{title} {description} " + " ".join(_text(r) for r in requirements),
        )
    )
    if not has_symbol_or_file_ref and not _items(task, "relevant_files"):
        score -= 10
        feedback.append("Reference specific repository files or symbols.")

    return max(0, score), feedback


def _score_relevance(
    task: dict,
    repository_context: dict | None,
) -> tuple[int, list[str]]:
    if not repository_context:
        return 50, [
            "Provide repository context to measure code-level relevance."
        ]

    relevant_files = _items(task, "relevant_files")
    candidates = repository_context.get("candidate_files", [])
    tests = repository_context.get("test_files", [])

    known_paths = set()

    for item in candidates + tests:
        if isinstance(item, dict):
            path = item.get("path") or item.get("file")
        else:
            path = item

        if path:
            known_paths.add(str(path).replace("\\", "/").lower())

    if not known_paths:
        return 50, [
            "Repository context contains no candidate or test file paths."
        ]

    matched = 0

    for path in relevant_files:
        normalized = str(path).replace("\\", "/").lower()

        if normalized in known_paths:
            matched += 1
        elif any(
            known.rsplit("/", 1)[-1] == normalized.rsplit("/", 1)[-1]
            for known in known_paths
        ):
            matched += 0.8

    score = round((matched / max(len(relevant_files), 1)) * 100)
    feedback = []

    if score < 100:
        feedback.append(
            "Connect the task more directly to files identified by repository analysis."
        )

    return max(0, min(100, score)), feedback


def _has_observable_outcome(description: str) -> bool:
    """Check whether a criterion describes an observable result."""

    normalized = description.strip().lower()

    outcome_patterns = [
        r"\b(?:must|shall|should)\s+(?:not\s+)?"
        r"(?:return|raise|reject|create|produce|contain|"
        r"validate|prevent|allow|include|exclude|update|"
        r"delete|save|preserve|fail|succeed)\b",

        r"\b(?:returns?|raises?|rejects?|creates?|produces?|"
        r"contains?|validates?|prevents?|allows?|includes?|"
        r"excludes?|updates?|deletes?|saves?|preserves?|"
        r"fails?|succeeds?|continues?)\b",

        r"\b(?:is|are)\s+(?:rejected|returned|created|"
        r"updated|deleted|saved|prevented|allowed)\b",
    ]

    return any(
        re.search(pattern, normalized)
        for pattern in outcome_patterns
    )



def _score_acceptance_criteria(task: dict) -> tuple[int, list[str]]:
    """Evaluate acceptance criteria for clarity and observable outcomes."""

    criteria = _items(task, "acceptance_criteria")

    if not criteria:
        return 0, ["Add measurable acceptance criteria."]

    scores = []
    feedback = []
    has_unobservable = False

    for criterion in criteria:
        description = _text(criterion).strip()
        score = 100

        if len(description) < 25:
            score -= 35

        if len(description.split()) < 5:
            score -= 25

        if any(
            re.search(rf"\b{re.escape(term)}\b", description.lower())
            for term in VAGUE_TERMS
        ):
            score -= 20

        if not _has_observable_outcome(description):
            score -= 35
            has_unobservable = True

        scores.append(max(0, score))

    result = round(mean(scores))

    if len(criteria) < 2:
        result = max(0, result - 20)
        feedback.append("Add at least two acceptance criteria.")

    if result < 80:
        feedback.append(
            "Make acceptance criteria measurable and independently verifiable."
        )

    if has_unobservable:
        feedback.append(
            "Describe observable outcomes, such as expected return values, "
            "errors, state changes, or system behavior."
        )

    return result, feedback



def _score_testability(task: dict) -> tuple[int, list[str]]:
    scenarios = _items(task, "test_scenarios")
    score = 100
    feedback = []

    if not scenarios:
        return 0, ["Add test scenarios describing expected behavior."]

    if len(scenarios) < 2:
        score -= 25
        feedback.append("Add more test scenarios.")

    short_scenarios = [
        scenario for scenario in scenarios
        if len(_text(scenario).split()) < 5
    ]

    if short_scenarios:
        score -= min(40, len(short_scenarios) * 15)
        feedback.append(
            "Make test scenarios specific enough to reproduce and verify."
        )

    return max(0, score), feedback


def _score_difficulty(task: dict) -> tuple[int, list[str]]:
    declared = _text(task.get("difficulty")).lower()

    try:
        estimated = assess_difficulty(task)
        estimated_level = _text(estimated.get("difficulty")).lower()
    except (TypeError, ValueError, AttributeError):
        return 50, ["Difficulty could not be independently estimated."]

    if declared == estimated_level:
        return 100, []

    levels = {"easy": 0, "medium": 1, "hard": 2}

    if declared not in levels or estimated_level not in levels:
        return 40, ["Review the task's declared difficulty."]

    difference = abs(levels[declared] - levels[estimated_level])

    if difference == 1:
        return 60, [
            f"Review difficulty: declared {declared}, estimated {estimated_level}."
        ]

    return 20, [
        f"Difficulty mismatch: declared {declared}, estimated {estimated_level}."
    ]


def _score_completeness(task: dict) -> tuple[int, list[str]]:
    required_fields = [
        "task_id",
        "title",
        "description",
        "difficulty",
        "relevant_files",
        "requirements",
        "acceptance_criteria",
        "test_scenarios",
    ]

    missing = [
        field for field in required_fields
        if not task.get(field)
    ]

    score = round(
        ((len(required_fields) - len(missing)) / len(required_fields)) * 100
    )

    feedback = []

    if missing:
        feedback.append(
            "Complete missing fields: " + ", ".join(missing)
        )

    return score, feedback


def score_task(
    task: Any,
    repository_context: dict | None = None,
) -> dict:
    """Calculate a weighted quality score for one coding task."""
    task_data = _to_dict(task)

    evaluators = {
        "instruction_clarity": _score_clarity(task_data),
        "repository_relevance": _score_relevance(
            task_data, repository_context
        ),
        "acceptance_criteria": _score_acceptance_criteria(task_data),
        "testability": _score_testability(task_data),
        "difficulty_calibration": _score_difficulty(task_data),
        "task_completeness": _score_completeness(task_data),
    }

    dimensions = {}
    recommendations = []

    for name, (raw_score, feedback) in evaluators.items():
        weight = WEIGHTS[name]
        weighted_score = round(raw_score * weight / 100, 2)

        dimensions[name] = {
            "score": raw_score,
            "weight": weight,
            "weighted_score": weighted_score,
        }

        recommendations.extend(feedback)

    overall = round(
        sum(item["weighted_score"] for item in dimensions.values()), 2
    )

    return {
        "task_id": task_data.get("task_id", "unknown"),
        "overall_score": overall,
        "grade": _grade(overall),
        "dimensions": dimensions,
        "recommendations": list(dict.fromkeys(recommendations)),
    }



def score_tasks(
    tasks: Iterable[Any],
    repository_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score multiple coding tasks and produce an aggregate report."""

    task_list = list(tasks)

    if not task_list:
        return {
            "total_tasks": 0,
            "average_score": 0.0,
            "grade": "unrated",
            "grade_distribution": {},
            "category_distribution": {},
            "dimension_averages": {},
            "results": [],
        }

    results = [
        score_task(
            task=task,
            repository_context=repository_context,
        )
        for task in task_list
    ]

    # Penalize semantic repetition across tasks in the same batch.
    for index, task in enumerate(task_list):
        if index == 0:
            continue
        max_sim = max(
            calculate_task_similarity(task, prev)
            for prev in task_list[:index]
        )
        if max_sim >= 0.80:
            penalized = max(0.0, round(results[index]["overall_score"] - 15.0, 2))
            results[index]["overall_score"] = penalized
            results[index]["grade"] = _grade(penalized)
            results[index]["semantic_originality_penalty"] = 15.0
            rec = "Differentiate task scope and acceptance criteria from similar tasks in the batch."
            if rec not in results[index]["recommendations"]:
                results[index]["recommendations"].append(rec)

    average_score = round(
        mean(result["overall_score"] for result in results),
        2,
    )

    grade_distribution = dict(
        Counter(result["grade"] for result in results)
    )

    category_distribution = dict(
        Counter(
            task.get("category") or categorize_task(task)
            if isinstance(task, dict)
            else categorize_task(_to_dict(task))
            for task in task_list
        )
    )

    dimension_names = results[0]["dimensions"].keys()

    dimension_averages = {
        name: round(
            mean(
                result["dimensions"][name]["score"]
                for result in results
            ),
            2,
        )
        for name in dimension_names
    }

    return {
        "total_tasks": len(results),
        "average_score": average_score,
        "grade": _grade(average_score),
        "grade_distribution": grade_distribution,
        "category_distribution": category_distribution,
        "dimension_averages": dimension_averages,
        "results": results,
    }
