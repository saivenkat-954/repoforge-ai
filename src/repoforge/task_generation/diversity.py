import re
from collections import Counter
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

DEFAULT_SIMILARITY_THRESHOLD: float = 0.80

TASK_CATEGORIES = {
    "feature": (
        "add",
        "implement",
        "create",
        "introduce",
        "support",
        "enable",
        "build",
    ),
    "bug_fix": (
        "fix",
        "resolve",
        "correct",
        "repair",
        "prevent",
    ),
    "refactoring": (
        "refactor",
        "restructure",
        "simplify",
        "reorganize",
        "clean up",
    ),
    "api": (
        "endpoint",
        "api",
        "route",
        "request",
        "response",
    ),
    "security": (
        "authentication",
        "authorization",
        "security",
        "permission",
        "access control",
    ),
    "performance": (
        "performance",
        "optimize",
        "caching",
        "cache",
        "efficient",
        "latency",
    ),
}


def categorize_task(task: Mapping[str, Any]) -> str:
    """Infer a task category from its title and description."""
    text = (f"{task.get('title', '')} {task.get('description', '')}").lower()

    scores = {
        category: sum(1 for keyword in keywords if keyword in text)
        for category, keywords in TASK_CATEGORIES.items()
    }

    best_category = max(scores, key=lambda cat: scores[cat])

    if scores[best_category] == 0:
        return "general"

    return best_category


def task_content_text(task: Mapping[str, Any] | Any) -> str:
    """Build normalized full-task text for deterministic similarity checks."""
    if hasattr(task, "model_dump"):
        task_data = task.model_dump()
    elif isinstance(task, Mapping):
        task_data = task
    else:
        raise TypeError("Task must be a mapping or Pydantic model")

    raw_criteria = task_data.get("acceptance_criteria") or []
    criteria_texts: list[str] = []
    for criterion in raw_criteria:
        if isinstance(criterion, Mapping):
            criteria_texts.append(str(criterion.get("description", "")))
        elif hasattr(criterion, "description"):
            criteria_texts.append(str(criterion.description))
        else:
            criteria_texts.append(str(criterion))

    parts = [
        str(task_data.get("title", "")),
        str(task_data.get("description", "")),
        *[str(item) for item in (task_data.get("relevant_files") or [])],
        *[str(item) for item in (task_data.get("requirements") or [])],
        *criteria_texts,
        *[str(item) for item in (task_data.get("test_scenarios") or [])],
    ]

    return " ".join(parts).casefold()


def _has_structured_fields(task: Mapping[str, Any] | Any) -> bool:
    if hasattr(task, "model_dump"):
        task_data = task.model_dump()
    elif isinstance(task, Mapping):
        task_data = task
    else:
        return False

    return any(
        bool(task_data.get(field))
        for field in (
            "relevant_files",
            "requirements",
            "acceptance_criteria",
            "test_scenarios",
        )
    )


def calculate_similarity(first: str, second: str) -> float:
    """Return a normalized similarity score between two strings."""
    return SequenceMatcher(
        None,
        first.lower().strip(),
        second.lower().strip(),
    ).ratio()


def _as_task_dict(task: Mapping[str, Any] | Any) -> Mapping[str, Any]:
    if hasattr(task, "model_dump"):
        return dict(task.model_dump())
    if isinstance(task, Mapping):
        return task
    raise TypeError("Task must be a mapping or Pydantic model")


def _extract_target_symbol(task_data: Mapping[str, Any]) -> str | None:
    evidence = task_data.get("evidence")
    if isinstance(evidence, Mapping):
        symbol = evidence.get("target_symbol")
        if isinstance(symbol, str) and symbol.strip():
            return symbol.strip().casefold()

    description = str(task_data.get("description", ""))
    match = re.search(
        r"Target\s+(?:function|class|interface|struct|symbol)\s*:\s*`([^`]+)`",
        description,
    )
    if match:
        return match.group(1).strip().casefold()

    title = str(task_data.get("title", ""))
    title_match = re.search(
        r"^(?:Refactor|Extend|Specify request handling for|Review sensitive operation in|"
        r"Define input validation for|Evaluate nested-loop cost in|Measure processing cost in|"
        r"Complete unfinished logic in|Handle failure cases in)\s+([A-Za-z_][\w.]*)\b",
        title.strip(),
    )
    if title_match:
        return title_match.group(1).strip().casefold()

    return None


def _normalized_files(task_data: Mapping[str, Any]) -> set[str]:
    files = {
        str(item).replace("\\", "/").strip().casefold()
        for item in (task_data.get("relevant_files") or [])
        if isinstance(item, str) and item.strip()
    }
    evidence = task_data.get("evidence")
    if isinstance(evidence, Mapping):
        source_path = evidence.get("source_path")
        if isinstance(source_path, str) and source_path.strip():
            files.add(source_path.replace("\\", "/").strip().casefold())
    return files


def _body_content_text(task_data: Mapping[str, Any]) -> str:
    raw_criteria = task_data.get("acceptance_criteria") or []
    criteria_texts: list[str] = []
    for criterion in raw_criteria:
        if isinstance(criterion, Mapping):
            criteria_texts.append(str(criterion.get("description", "")))
        elif hasattr(criterion, "description"):
            criteria_texts.append(str(criterion.description))
        else:
            criteria_texts.append(str(criterion))

    evidence_items: list[str] = []
    evidence = task_data.get("evidence")
    if isinstance(evidence, Mapping):
        ev_type = evidence.get("evidence_type")
        if isinstance(ev_type, str) and ev_type:
            evidence_items.append(ev_type)
        for item in evidence.get("evidence_items") or []:
            if isinstance(item, str):
                evidence_items.append(item)

    parts = [
        str(task_data.get("description", "")),
        *evidence_items,
        *[str(item) for item in (task_data.get("requirements") or [])],
        *criteria_texts,
        *[str(item) for item in (task_data.get("test_scenarios") or [])],
    ]
    return " ".join(parts).casefold()


def calculate_task_similarity(
    first: Mapping[str, Any] | Any,
    second: Mapping[str, Any] | Any,
) -> float:
    """
    Compare two tasks while prioritizing repository-specific targets
    (source files and target symbols) over shared template boilerplate.
    """
    if _has_structured_fields(first) and _has_structured_fields(second):
        first_data = _as_task_dict(first)
        second_data = _as_task_dict(second)

        files_a = _normalized_files(first_data)
        files_b = _normalized_files(second_data)
        if files_a and files_b:
            file_sim = len(files_a & files_b) / len(files_a | files_b)
        else:
            file_sim = 1.0 if files_a == files_b else 0.0

        title_sim = calculate_similarity(
            str(first_data.get("title", "")),
            str(second_data.get("title", "")),
        )

        sym_a = _extract_target_symbol(first_data)
        sym_b = _extract_target_symbol(second_data)
        if sym_a and sym_b:
            symbol_sim = 1.0 if sym_a == sym_b else 0.0
        elif sym_a or sym_b:
            symbol_sim = 0.0
        else:
            symbol_sim = title_sim

        body_sim = SequenceMatcher(
            None,
            _body_content_text(first_data),
            _body_content_text(second_data),
        ).ratio()

        return 0.25 * file_sim + 0.25 * symbol_sim + 0.20 * title_sim + 0.30 * body_sim

    first_summary = (
        f"{first.get('title', '')} {first.get('description', '')}"
        if isinstance(first, Mapping)
        else task_content_text(first)
    )
    second_summary = (
        f"{second.get('title', '')} {second.get('description', '')}"
        if isinstance(second, Mapping)
        else task_content_text(second)
    )
    return calculate_similarity(first_summary, second_summary)


def find_similar_tasks(
    new_task: Mapping[str, Any],
    existing_tasks: Sequence[Mapping[str, Any]],
    threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
) -> list[dict[str, Any]]:
    """Find existing tasks that are too similar to a new task."""
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1")

    matches = []

    for existing in existing_tasks:
        similarity = calculate_task_similarity(
            new_task,
            existing,
        )

        if similarity >= threshold:
            matches.append(
                {
                    "task_id": existing.get("task_id"),
                    "similarity": round(similarity, 4),
                }
            )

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
        task.get("category") if task.get("category") in TASK_CATEGORIES else categorize_task(task)
        for task in tasks
    ]

    distribution = Counter(categories)
    unique_categories = len(distribution)

    category_coverage = unique_categories / len(TASK_CATEGORIES)

    total = len(categories)
    proportions = [count / total for count in distribution.values()]

    concentration = sum(proportion**2 for proportion in proportions)

    balance_score = 1 - concentration

    if len(distribution) == 1:
        balance_score = 0.0

    normalized_balance = balance_score / (1 - 1 / len(TASK_CATEGORIES))

    score = (category_coverage * 0.5 + normalized_balance * 0.5) * 100

    return {
        "score": round(score, 2),
        "unique_categories": unique_categories,
        "category_distribution": dict(distribution),
        "total_tasks": total,
    }
