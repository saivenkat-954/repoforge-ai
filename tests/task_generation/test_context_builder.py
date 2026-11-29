
import pytest

from repoforge.task_generation.context_builder import build_context


def test_builds_repository_context(tmp_path):
    source = tmp_path / "app.py"
    source.write_text(
        "def get_users():\n    return []\n",
        encoding="utf-8",
    )

    report = {
        "repository": "sample-api",
        "summary": {
            "total_files": 2,
            "languages": {"Python": 1},
            "functions": 1,
            "classes": 0,
        },
        "frameworks": ["FastAPI", "Pytest"],
        "dependencies": ["fastapi", "pytest"],
        "code_analysis": [
            {
                "path": "app.py",
                "functions": [{"name": "get_users"}],
                "classes": [],
                "imports": ["fastapi"],
            },
            {
                "path": "tests/test_app.py",
                "functions": [{"name": "test_get_users"}],
                "classes": [],
                "imports": [],
            },
        ],
    }

    context = build_context(tmp_path, report)

    assert context["repository"] == "sample-api"
    assert "FastAPI" in context["frameworks"]
    assert len(context["candidate_files"]) == 1
    assert context["candidate_files"][0]["path"] == "app.py"
    assert "tests/test_app.py" in context["test_files"]
    assert "REST API development" in context["available_capabilities"]


def test_rejects_invalid_repository(tmp_path):
    invalid_path = tmp_path / "missing"

    with pytest.raises(ValueError):
        build_context(invalid_path, {})


def test_respects_max_files(tmp_path):
    for name in ["a.py", "b.py", "c.py"]:
        (tmp_path / name).write_text(
            "def example():\n    pass\n",
            encoding="utf-8",
        )

    report = {
        "summary": {"languages": {"Python": 3}},
        "code_analysis": [
            {
                "path": name,
                "functions": [{"name": "example"}],
                "classes": [],
                "imports": [],
            }
            for name in ["a.py", "b.py", "c.py"]
        ],
    }

    context = build_context(tmp_path, report, max_files=2)

    assert len(context["candidate_files"]) == 2
