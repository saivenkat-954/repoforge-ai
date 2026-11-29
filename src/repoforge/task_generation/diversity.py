
from collections import Counter
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any


TASK_CATEGORIES = {
    "feature": (
        "add", "implement", "create", "introduce", "support",
        "enable", "build",
    ),
    "bug_fix": (
        "fix", "resolve", "correct", "repair", "prevent",
    ),
    "refactoring": (
        "refactor", "restructure", "simplify", "reorganize",
        "clean up",
    ),
    "api": (
        "endpoint", "api", "route", "request", "response",
    ),
    "security": (
        "authentication", "authorization", "security",
        "permission", "access control",
    ),
    "performance": (
        "performance", "optimize", "caching", "cache",
        "efficient", "latency",
    ),
}


def categorize_task(task: Mapping[str, Any]) -> str:
    """Infer a task category from its title and description."""
    text = (
        f"{task.get('title', '')} "
        f"{task.get('description', '')}"
    ).lower()

    scores = {
        category: sum(
            1 for keyword in keywords if keyword in text
        )
        for category, keywords in TASK_CATEGORIES.items()
    }

    best_category = max(scores, key=scores.get)

    if scores[best_category] == 0:
        return "general"

    return best_category


def calculate_similarity(first: str, second: str) -> float:
    """Return a normalized similarity score between two strings."""
    return SequenceMatcher(
        None,
        first.lower().strip(),
        second.lower().strip(),
    ).ratio()


def find_similar_tasks(
    new_task: Mapping[str, Any],
    existing_tasks: Sequence[Mapping[str, Any]],
    threshold: float = 0.80,
) -> list[dict[str, Any]]:
    """Find existing tasks that are too similar to a new task."""
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1")

    new_text = (
        f"{new_task.get('title', '')} "
        f"{new_task.get('description', '')}"
    )

    matches = []

    for existing in existing_tasks:
        existing_text = (
            f"{existing.get('title', '')} "
            f"{existing.get('description', '')}"
        )

        similarity = calculate_similarity(
            new_text,
            existing_text,
        )

        if similarity >= threshold:
            matches.append({
                "task_id": existing.get("task_id"),
                "similarity": round(similarity, 4),
            })

    return matches


def calculate_diversity_score(
    tasks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Measure category distribution and task variety."""
    if not tasks:
        return {
            "score": 0.0,
            "unique_categories": 0,
            "category_distribution": {},
            "total_tasks": 0,
        }

    categories = [
        categorize_task(task)
        for task in tasks
    ]

    distribution = Counter(categories)
    unique_categories = len(distribution)

    category_coverage = (
        unique_categories / len(TASK_CATEGORIES)
    )

    total = len(categories)
    proportions = [
        count / total
        for count in distribution.values()
    ]

    concentration = sum(
        proportion ** 2
        for proportion in proportions
    )

    balance_score = 1 - concentration

    if len(distribution) == 1:
        balance_score = 0.0

    normalized_balance = (
        balance_score / (1 - 1 / len(TASK_CATEGORIES))
    )

    score = (
        category_coverage * 0.5
        + normalized_balance * 0.5
    ) * 100

    return {
        "score": round(score, 2),
        "unique_categories": unique_categories,
        "category_distribution": dict(distribution),
        "total_tasks": total,
    }
