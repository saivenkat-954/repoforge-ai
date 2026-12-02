import inspect

import pytest

from repoforge.task_generation.diversity import (
    DEFAULT_SIMILARITY_THRESHOLD,
    calculate_diversity_score,
    calculate_similarity,
    calculate_task_similarity,
    categorize_task,
    find_similar_tasks,
)


def test_categorizes_feature_task():
    task = {
        "title": "Add user profile",
        "description": "Implement a profile management feature.",
    }
    assert categorize_task(task) == "feature"


def test_categorizes_security_task():
    task = {
        "title": "Improve authentication",
        "description": "Add authorization and permission checks.",
    }
    assert categorize_task(task) == "security"


def test_calculates_similarity():
    score = calculate_similarity(
        "Add user authentication",
        "Add user authentication",
    )
    assert score == 1.0


def test_detects_similar_tasks():
    new_task = {
        "task_id": "new",
        "title": "Add user authentication",
        "description": "Implement login authentication.",
    }

    existing = [
        {
            "task_id": "old",
            "title": "Add user authentication",
            "description": "Implement login authentication.",
        }
    ]

    matches = find_similar_tasks(new_task, existing)

    assert len(matches) == 1
    assert matches[0]["task_id"] == "old"


def test_rejects_invalid_similarity_threshold():
    with pytest.raises(ValueError):
        find_similar_tasks({}, [], threshold=1.5)


def test_calculates_diversity_score():
    tasks = [
        {"title": "Add user profile", "description": "Create a profile."},
        {"title": "Fix login error", "description": "Resolve a bug."},
        {"title": "Refactor database", "description": "Refactor the data layer."},
        {"title": "Optimize caching", "description": "Improve performance."},
    ]

    result = calculate_diversity_score(tasks)

    assert result["total_tasks"] == 4
    assert result["unique_categories"] >= 3
    assert 0 <= result["score"] <= 100


def test_empty_task_list_returns_zero():
    result = calculate_diversity_score([])

    assert result["score"] == 0.0
    assert result["total_tasks"] == 0


def test_find_similar_tasks_uses_full_content_when_structured():
    shared_requirements = [
        "Map the responsibilities and observable behavior before changing its structure.",
        "Extract or simplify cohesive logic without introducing unnecessary abstractions.",
        "Keep public signatures, return values, exceptions, and side effects compatible.",
    ]
    shared_criteria = [
        {"description": "The refactored code preserves documented behavior and public interface."},
        {"description": "Existing tests pass, with focused tests covering newly separated logic."},
    ]
    shared_scenarios = [
        "Run existing tests that exercise the target before and after the refactor.",
        "Test each extracted or reorganized path with representative inputs.",
    ]

    first = {
        "task_id": "RF-11111111",
        "title": "Refactor _get_source_evidence in evidence_detector.py",
        "description": (
            "Refactor `_get_source_evidence`, which the analyzer identified as structurally "
            "complex. Separate cohesive responsibilities where useful and avoid behavior changes."
        ),
        "relevant_files": ["src/repoforge/task_generation/evidence_detector.py"],
        "requirements": shared_requirements,
        "acceptance_criteria": shared_criteria,
        "test_scenarios": shared_scenarios,
    }
    distinct_target = {
        "task_id": "RF-22222222",
        "title": "Refactor _score_relevance in scorer.py",
        "description": (
            "Refactor `_score_relevance`, which the analyzer identified as structurally "
            "complex. Separate cohesive responsibilities where useful and avoid behavior changes."
        ),
        "relevant_files": ["src/repoforge/scorer.py"],
        "requirements": shared_requirements,
        "acceptance_criteria": shared_criteria,
        "test_scenarios": shared_scenarios,
    }
    genuine_duplicate = {
        "task_id": "RF-33333333",
        "title": "Refactor _get_source_evidence in evidence_detector.py",
        "description": (
            "Refactor `_get_source_evidence`, which the analyzer identified as structurally "
            "complex. Separate cohesive responsibilities and avoid behavior changes."
        ),
        "relevant_files": ["src/repoforge/task_generation/evidence_detector.py"],
        "requirements": shared_requirements,
        "acceptance_criteria": shared_criteria,
        "test_scenarios": shared_scenarios,
    }

    assert find_similar_tasks(distinct_target, [first], threshold=0.82) == []

    matches = find_similar_tasks(genuine_duplicate, [first], threshold=0.82)
    assert len(matches) == 1
    assert matches[0]["task_id"] == "RF-11111111"
    assert matches[0]["similarity"] >= 0.82


def test_find_similar_tasks_uses_default_similarity_threshold_080():
    assert DEFAULT_SIMILARITY_THRESHOLD == 0.80
    default_param = inspect.signature(find_similar_tasks).parameters["threshold"].default
    assert default_param == 0.80

    base = {
        "task_id": "RF-BASE",
        "title": "Validate webhook signature header",
        "description": "Verify HMAC signature on incoming webhook requests.",
    }
    # Pair with similarity >= 0.80 matches without explicit threshold
    near_dup = {
        "task_id": "RF-DUP",
        "title": "Validate webhook signature headers",
        "description": "Verify HMAC signature on incoming webhook requests!",
    }
    assert calculate_task_similarity(near_dup, base) >= 0.80
    assert len(find_similar_tasks(near_dup, [base])) == 1

    # Pair with similarity < 0.80 does not match by default
    different = {
        "task_id": "RF-DIFF",
        "title": "Parse CSV export rows",
        "description": "Stream rows from uploaded CSV files into records.",
    }
    assert calculate_task_similarity(different, base) < 0.80
    assert find_similar_tasks(different, [base]) == []


def test_single_category_diversity_has_zero_balance_and_general_fallback():
    general_task = {
        "title": "Update module docstrings",
        "description": "Clarify parameter notes in helper functions.",
    }
    assert categorize_task(general_task) == "general"

    single_category_tasks = [
        {"title": "Add user profile", "description": "Create a profile."},
        {"title": "Add billing address", "description": "Support saved addresses."},
    ]
    result = calculate_diversity_score(single_category_tasks)

    assert result["unique_categories"] == 1
    assert result["category_distribution"] == {"feature": 2}
    # With 1 of 6 categories and balance_score == 0.0:
    # score = ((1 / 6) * 0.5 + 0.0 * 0.5) * 100 = 8.33
    assert result["score"] == 8.33
