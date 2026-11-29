from repoforge.task_generation.context_builder import build_context


def test_excludes_init_files_from_test_files(tmp_path):
    init_file = tmp_path / "tests" / "intelligence" / "__init__.py"
    init_file.parent.mkdir(parents=True)
    init_file.write_text("", encoding="utf-8")

    actual_test = tmp_path / "tests" / "test_app.py"
    actual_test.write_text(
        "def test_app_runs():\n    assert True\n",
        encoding="utf-8",
    )

    report = {
        "summary": {"languages": {"Python": 2}},
        "code_analysis": [
            {
                "path": "tests/intelligence/__init__.py",
                "functions": [],
                "classes": [],
                "imports": [],
            },
            {
                "path": "tests/test_app.py",
                "functions": [{"name": "test_app_runs"}],
                "classes": [],
                "imports": [],
            },
        ],
    }

    context = build_context(tmp_path, report)

    assert "tests/test_app.py" in context["test_files"]
    assert "tests/intelligence/__init__.py" not in context["test_files"]


def test_collects_test_file_details(tmp_path):
    test_file = tmp_path / "tests" / "test_app.py"
    test_file.parent.mkdir(parents=True)

    test_file.write_text(
        "def test_get_users():\n    assert get_users() == []\n",
        encoding="utf-8",
    )

    report = {
        "summary": {"languages": {"Python": 1}},
        "code_analysis": [
            {
                "path": "tests/test_app.py",
                "functions": [{"name": "test_get_users"}],
                "classes": [],
                "imports": ["pytest"],
            }
        ],
    }

    context = build_context(tmp_path, report)

    assert len(context["test_file_details"]) == 1

    details = context["test_file_details"][0]

    assert details["path"] == "tests/test_app.py"
    assert "test_get_users" in details["functions"]
    assert "pytest" in details["imports"]
    assert "def test_get_users" in details["source_excerpt"]


def test_rejects_unsafe_repository_paths(tmp_path):
    outside_file = tmp_path.parent / "outside.py"
    outside_file.write_text(
        "def unsafe():\n    pass\n",
        encoding="utf-8",
    )

    report = {
        "summary": {"languages": {"Python": 1}},
        "code_analysis": [
            {
                "path": "../outside.py",
                "functions": [{"name": "unsafe"}],
                "classes": [],
                "imports": [],
            }
        ],
    }

    context = build_context(tmp_path, report)

    assert context["candidate_files"] == []
    assert context["test_files"] == []


def test_preserves_enriched_function_metadata(tmp_path):
    from repoforge.task_generation.context_builder import build_context

    source_file = tmp_path / "service.py"
    source_file.write_text(
        'def get_user(user_id: int) -> str:\n    """Retrieve a user."""\n    return str(user_id)\n',
        encoding="utf-8",
    )

    report = {
        "summary": {"languages": {"Python": 1}},
        "code_analysis": [
            {
                "path": "service.py",
                "functions": [
                    {
                        "name": "get_user",
                        "line": 1,
                        "end_line": 3,
                        "async": False,
                        "parameters": ["user_id"],
                        "return_annotation": "str",
                        "docstring": "Retrieve a user.",
                        "decorators": [],
                    }
                ],
                "classes": [],
                "imports": [],
            }
        ],
    }

    context = build_context(tmp_path, report)

    candidate = context["candidate_files"][0]

    assert candidate["functions"] == ["get_user"]
    assert candidate["function_details"][0]["parameters"] == ["user_id"]
    assert candidate["function_details"][0]["return_annotation"] == "str"
    assert candidate["function_details"][0]["docstring"] == "Retrieve a user."
    assert candidate["function_details"][0]["end_line"] == 3


def test_preserves_enriched_class_metadata(tmp_path):
    from repoforge.task_generation.context_builder import build_context

    source_file = tmp_path / "users.py"
    source_file.write_text(
        "class UserService:\n"
        '    """User operations."""\n'
        "    def get_user(self, user_id):\n"
        "        return user_id\n",
        encoding="utf-8",
    )

    report = {
        "summary": {"languages": {"Python": 1}},
        "code_analysis": [
            {
                "path": "users.py",
                "functions": [],
                "classes": [
                    {
                        "name": "UserService",
                        "line": 1,
                        "end_line": 4,
                        "methods": ["get_user"],
                        "method_details": [
                            {
                                "name": "get_user",
                                "parameters": ["self", "user_id"],
                            }
                        ],
                        "bases": ["BaseService"],
                        "docstring": "User operations.",
                    }
                ],
                "imports": [],
            }
        ],
    }

    context = build_context(tmp_path, report)

    candidate = context["candidate_files"][0]
    class_detail = candidate["class_details"][0]

    assert candidate["classes"] == ["UserService"]
    assert class_detail["bases"] == ["BaseService"]
    assert class_detail["docstring"] == "User operations."
    assert class_detail["methods"] == ["get_user"]
    assert class_detail["method_details"][0]["parameters"] == [
        "self",
        "user_id",
    ]


def test_supports_legacy_string_metadata(tmp_path):
    from repoforge.task_generation.context_builder import build_context

    (tmp_path / "legacy.py").write_text(
        "def main():\n    return True\n",
        encoding="utf-8",
    )

    report = {
        "summary": {"languages": {"Python": 1}},
        "code_analysis": [
            {
                "path": "legacy.py",
                "functions": ["main"],
                "classes": ["LegacyService"],
                "imports": ["os"],
            }
        ],
    }

    context = build_context(tmp_path, report)
    candidate = context["candidate_files"][0]

    assert candidate["functions"] == ["main"]
    assert candidate["classes"] == ["LegacyService"]
    assert candidate["function_details"] == []
    assert candidate["class_details"] == []
