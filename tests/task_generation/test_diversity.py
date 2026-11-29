
import pytest

from repoforge.task_generation.diversity import (
    categorize_task,
    calculate_similarity,
    find_similar_tasks,
    calculate_diversity_score,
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

    existing = [{
        "task_id": "old",
        "title": "Add user authentication",
        "description": "Implement login authentication.",
    }]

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
