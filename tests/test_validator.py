import pytest

from repoforge.validator import validate_task, validate_tasks


@pytest.mark.parametrize(
    "threshold",
    [True, False, "0.8", None, -0.1, 1.1],
)
def test_invalid_similarity_threshold_fails(tmp_path, threshold):
    with pytest.raises(ValueError):
        validate_tasks([], tmp_path, similarity_threshold=threshold)


def test_duplicate_task_ids_are_detected(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text("print('hello')")

    first = make_valid_task(task_id="task-001")
    second = make_valid_task(task_id="task-001")

    second["title"] = "Reject malformed payloads in example module"
    second["description"] = (
        "Reject malformed request payloads before they reach "
        "the example processing service and return a structured error."
    )
    second["requirements"] = [
        "Reject malformed request payloads before invoking the processing service."
    ]
    second["acceptance_criteria"] = [
        {"description": "Malformed payloads return a structured client error."},
        {"description": "Valid payloads reach the processing service unchanged."},
    ]
    second["test_scenarios"] = [
        "Submit malformed JSON and verify a structured client error.",
        "Submit valid JSON and verify the processing service receives it.",
    ]

    result = validate_tasks([first, second], tmp_path)

    assert result["passed"] == 1
    assert result["failed"] == 1
    assert any("task_id" in error.lower() for error in result["results"][1]["errors"])


def test_similarity_considers_full_task_content(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text("print('hello')")

    first = make_valid_task(task_id="task-001")
    second = make_valid_task(task_id="task-002")

    second["requirements"] = [
        "Reject malformed JSON payloads before invoking the registration service."
    ]
    second["acceptance_criteria"] = [
        {"description": "Malformed JSON returns HTTP 400 without invoking registration."},
        {"description": "Valid JSON reaches registration with normalized account details."},
    ]
    second["test_scenarios"] = [
        "Submit malformed JSON and verify HTTP 400 without service invocation.",
        "Submit valid JSON and verify normalized account details reach registration.",
    ]

    result = validate_tasks(
        [first, second],
        tmp_path,
        similarity_threshold=0.95,
    )

    assert result["duplicate_pairs"] == []
    assert result["passed"] == 2


def make_valid_task(file_path="src/example.py", task_id="task-001"):
    return {
        "task_id": task_id,
        "title": "Add input validation to example module",
        "description": (
            "Improve the example module by validating incoming values "
            "before processing them and returning clear errors."
        ),
        "difficulty": "medium",
        "relevant_files": [file_path],
        "requirements": ["Validate incoming values before processing each request."],
        "acceptance_criteria": [
            {"description": ("Invalid input returns a clear validation error.")},
            {"description": ("Valid input continues through the processing workflow.")},
        ],
        "test_scenarios": [
            "Submit an invalid value and verify the validation error.",
            "Submit a valid value and verify successful processing.",
        ],
    }


def test_valid_task_passes(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text("def example():\n    return True\n")

    result = validate_task(make_valid_task(), tmp_path)

    assert result["passed"] is True
    assert result["status"] == "passed"
    assert result["errors"] == []


def test_missing_relevant_file_fails(tmp_path):
    result = validate_task(make_valid_task(), tmp_path)

    assert result["passed"] is False
    assert any("does not exist" in error for error in result["errors"])


def test_path_traversal_fails(tmp_path):
    result = validate_task(
        make_valid_task("../outside.py"),
        tmp_path,
    )

    assert result["passed"] is False
    assert any("Unsafe" in error or "outside repository" in error for error in result["errors"])


def test_invalid_schema_fails(tmp_path):
    task = make_valid_task()
    task["title"] = "Short"

    result = validate_task(task, tmp_path)

    assert result["passed"] is False
    assert any("Schema validation failed" in error for error in result["errors"])


def test_vague_requirement_fails(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text("print('hello')")

    task = make_valid_task()
    task["requirements"] = ["Make it better"]

    result = validate_task(task, tmp_path)

    assert result["passed"] is False
    assert any("Requirement" in error for error in result["errors"])


def test_duplicate_tasks_are_detected(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text("print('hello')")

    first = make_valid_task(task_id="task-001")
    second = make_valid_task(task_id="task-002")

    result = validate_tasks([first, second], tmp_path)

    assert result["total_tasks"] == 2
    assert result["passed"] == 1
    assert result["failed"] == 1
    assert len(result["duplicate_pairs"]) == 1

    assert result["results"][0]["passed"] is True
    assert result["results"][1]["passed"] is False

    assert any("duplicate" in error.lower() for error in result["results"][1]["errors"])


def test_empty_task_list(tmp_path):
    result = validate_tasks([], tmp_path)

    assert result["total_tasks"] == 0
    assert result["passed"] == 0
    assert result["failed"] == 0
    assert result["success_rate"] == 0.0
    assert result["all_passed"] is True


def test_distinct_refactoring_targets_with_shared_template_are_not_duplicates(tmp_path):
    (tmp_path / "src" / "repoforge" / "task_generation").mkdir(parents=True)
    (tmp_path / "src" / "repoforge" / "task_generation" / "evidence_detector.py").write_text(
        "def _get_source_evidence(source):\n    return {}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "repoforge" / "scorer.py").write_text(
        "def _score_relevance(task, repository_context):\n    return 100, []\n",
        encoding="utf-8",
    )

    shared_criteria = [
        {"description": "The refactored code preserves documented behavior and public interface."},
        {"description": "Existing tests pass, with focused tests covering newly separated logic."},
    ]
    shared_scenarios = [
        "Run existing tests that exercise the target before and after the refactor.",
        "Test each extracted or reorganized path with representative inputs.",
    ]

    task_a = {
        "task_id": "RF-75dc0586",
        "title": "Refactor _get_source_evidence in evidence_detector.py",
        "description": (
            "Refactor `_get_source_evidence`, which the analyzer identified as structurally "
            "complex or unusually large. Separate cohesive responsibilities where useful, "
            "keep the public contract stable, and avoid behavior changes.\n\n"
            "Target function: `_get_source_evidence`."
        ),
        "difficulty": "easy",
        "relevant_files": ["src/repoforge/task_generation/evidence_detector.py"],
        "requirements": [
            "Map the responsibilities and observable behavior of `_get_source_evidence`.",
            "Extract or simplify cohesive logic without introducing unnecessary abstractions.",
            "Keep public signatures, return values, exceptions, and side effects compatible.",
        ],
        "acceptance_criteria": shared_criteria,
        "test_scenarios": shared_scenarios,
    }
    task_b = {
        "task_id": "RF-572ffef3",
        "title": "Refactor _score_relevance in scorer.py",
        "description": (
            "Refactor `_score_relevance`, which the analyzer identified as structurally "
            "complex or unusually large. Separate cohesive responsibilities where useful, "
            "keep the public contract stable, and avoid behavior changes.\n\n"
            "Target function: `_score_relevance`."
        ),
        "difficulty": "easy",
        "relevant_files": ["src/repoforge/scorer.py"],
        "requirements": [
            "Map the responsibilities and observable behavior of `_score_relevance`.",
            "Extract or simplify cohesive logic without introducing unnecessary abstractions.",
            "Keep public signatures, return values, exceptions, and side effects compatible.",
        ],
        "acceptance_criteria": shared_criteria,
        "test_scenarios": shared_scenarios,
    }

    result = validate_tasks([task_a, task_b], tmp_path)
    assert result["passed"] == 2
    assert result["failed"] == 0
    assert result["duplicate_pairs"] == []


def test_identical_tasks_targeting_same_function_are_rejected(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "example.py").write_text(
        "def process_items(items):\n    return items\n", encoding="utf-8"
    )
    first = make_valid_task(task_id="RF-SAME-1")
    first["title"] = "Refactor process_items in example.py"
    first["description"] = (
        "Refactor `process_items` in `src/example.py` to simplify control flow.\n"
        "Target function: `process_items`."
    )
    second = {**first, "task_id": "RF-SAME-2"}

    result = validate_tasks([first, second], tmp_path)
    assert result["passed"] == 1
    assert result["failed"] == 1
    assert len(result["duplicate_pairs"]) == 1
