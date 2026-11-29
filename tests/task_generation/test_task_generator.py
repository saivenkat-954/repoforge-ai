
import pytest

from repoforge.task_generation.schemas import CodingTask
from repoforge.task_generation.task_generator import generate_tasks


@pytest.fixture
def repository_context():
    return {
        "repository": "sample-project",
        "candidate_files": [
            {
                "path": "src/app.py",
                "functions": ["main"],
                "classes": [],
            }
        ],
        "test_files": ["tests/test_app.py"],
    }


def test_generates_valid_coding_tasks(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["generated_count"] == 3
    assert len(result["tasks"]) == 3

    for task in result["tasks"]:
        validated = CodingTask.model_validate(task)
        assert validated.title
        assert validated.relevant_files


def test_generates_tasks_from_single_candidate_file(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["generated_count"] == 3
    assert all(
        "src/app.py" in task["relevant_files"]
        for task in result["tasks"]
    )


def test_includes_difficulty_and_diversity(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["diversity"]["total_tasks"] == 3

    for task in result["tasks"]:
        assert task["difficulty"] in {"easy", "medium", "hard"}
        assert "difficulty_assessment" in task
        assert "category" in task


def test_rejects_empty_candidate_files(repository_context):
    repository_context["candidate_files"] = []

    with pytest.raises(ValueError):
        generate_tasks(repository_context)


def test_rejects_invalid_task_count(repository_context):
    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=0)

    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=7)


def test_rejects_boolean_task_count(repository_context):
    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=True)



def test_skips_duplicate_tasks(repository_context):
    existing_tasks = [{
        "task_id": "existing-1",
        "title": "Extend functionality in app.py",
        "description": (
            "Implement a meaningful extension to the existing "
            "functionality in src/app.py. Preserve existing behavior "
            "while adding clearly defined and testable capabilities."
        ),
    }]

    result = generate_tasks(
        repository_context,
        count=1,
        existing_tasks=existing_tasks,
    )

    assert result["skipped_duplicates"] == 1
    assert result["generated_count"] == 1

    # The generator should continue and find a unique alternative.
    assert result["tasks"][0]["title"] != existing_tasks[0]["title"]
