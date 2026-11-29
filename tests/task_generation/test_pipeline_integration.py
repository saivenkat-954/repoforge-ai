from repoforge.task_generation.task_generator import generate_tasks


def test_generator_runs_independent_validation(tmp_path):
    source_file = tmp_path / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text(
        "def process(value):\n"
        "    return value\n"
    )

    context = {
        "repository": "test-repository",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/example.py",
                "score": 5,
                "functions": ["process"],
                "classes": [],
                "imports": [],
                "source_excerpt": "def process(value): return value",
            }
        ],
        "test_files": [],
    }

    result = generate_tasks(context, count=3)

    assert result["validation_status"] == "completed"
    assert result["validation"]["total_tasks"] == 3

    assert (
        result["verified_count"] + result["rejected_count"]
        == result["generated_count"]
    )

    assert result["verified_count"] >= 1


def test_generator_skips_validation_without_repository_path():
    context = {
        "repository": "test-repository",
        "candidate_files": [
            {
                "path": "src/example.py",
                "score": 5,
                "functions": ["process"],
                "classes": [],
                "imports": [],
                "source_excerpt": "def process(value): return value",
            }
        ],
        "test_files": [],
    }

    result = generate_tasks(context, count=2)

    assert result["generated_count"] == 2
    assert result["validation_status"] == "skipped"
    assert result["verified_count"] == 0
