from repoforge.validator import validate_task, validate_tasks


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
        "requirements": [
            "Validate incoming values before processing each request."
        ],
        "acceptance_criteria": [
            {
                "description": (
                    "Invalid input returns a clear validation error."
                )
            },
            {
                "description": (
                    "Valid input continues through the processing workflow."
                )
            },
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
    assert any(
        "does not exist" in error
        for error in result["errors"]
    )


def test_path_traversal_fails(tmp_path):
    result = validate_task(
        make_valid_task("../outside.py"),
        tmp_path,
    )

    assert result["passed"] is False
    assert any(
        "Unsafe" in error or "outside repository" in error
        for error in result["errors"]
    )


def test_invalid_schema_fails(tmp_path):
    task = make_valid_task()
    task["title"] = "Short"

    result = validate_task(task, tmp_path)

    assert result["passed"] is False
    assert any(
        "Schema validation failed" in error
        for error in result["errors"]
    )


def test_vague_requirement_fails(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text("print('hello')")

    task = make_valid_task()
    task["requirements"] = ["Make it better"]

    result = validate_task(task, tmp_path)

    assert result["passed"] is False
    assert any(
        "Requirement" in error
        for error in result["errors"]
    )


def test_duplicate_tasks_are_detected(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text("print('hello')")

    first = make_valid_task(task_id="task-001")
    second = make_valid_task(task_id="task-002")

    result = validate_tasks([first, second], tmp_path)

    assert result["total_tasks"] == 2
    assert result["failed"] == 2
    assert len(result["duplicate_pairs"]) == 1


def test_empty_task_list(tmp_path):
    result = validate_tasks([], tmp_path)

    assert result["total_tasks"] == 0
    assert result["passed"] == 0
    assert result["failed"] == 0
    assert result["success_rate"] == 0.0
    assert result["all_passed"] is True