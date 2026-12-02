from repoforge.task_generation.context_builder import _read_source_file, build_context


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


def test_build_context_forwards_m11_fields_preserves_max_files_and_scores_class_only(tmp_path):
    files = []
    for idx in range(14):
        name = f"mod_{idx:02d}.py"
        (tmp_path / name).write_text(
            f"class Service{idx}:\n    def run(self):\n        return {idx}\n",
            encoding="utf-8",
        )
        files.append(
            {
                "path": name,
                "functions": [],
                "classes": [
                    {
                        "name": f"Service{idx}",
                        "line": 1,
                        "end_line": 3,
                        "methods": ["run"],
                        "method_details": [{"name": "run", "parameters": ["self"]}],
                    }
                ],
                "imports": ["json"],
                "import_details": [
                    {
                        "module": "json",
                        "names": ["json"],
                        "level": 0,
                        "is_relative": False,
                        "resolved_path": None,
                    }
                ],
                "local_dependencies": ["mod_01.py"] if idx == 0 else [],
                "referenced_by_count": 1 if idx == 1 else 0,
            }
        )

    report = {
        "summary": {"languages": {"Python": 14}, "total_files": 14, "functions": 0, "methods": 14},
        "architecture": {"has_src": False, "has_tests": False},
        "api_endpoints": [
            {
                "path": "/health",
                "method": "GET",
                "handler_symbol": "run",
                "file_path": "mod_00.py",
                "line": 2,
                "framework_hint": "FastAPI",
                "analysis_basis": "ast_decorator",
            }
        ],
        "code_analysis": files,
    }

    context = build_context(tmp_path, report)

    assert len(context["candidate_files"]) == 12
    assert context["architecture"] == {"has_src": False, "has_tests": False}
    assert len(context["api_endpoints"]) == 1
    assert context["repository_summary"]["methods"] == 14

    first = next(c for c in context["candidate_files"] if c["path"] == "mod_00.py")
    assert first["score"] > 0
    assert first["import_details"][0]["module"] == "json"
    assert first["local_dependencies"] == ["mod_01.py"]
    assert first["referenced_by_count"] == 0
    assert len(first["api_endpoints"]) == 1
    assert first["api_endpoints"][0]["path"] == "/health"

    second = next(c for c in context["candidate_files"] if c["path"] == "mod_01.py")
    assert second["referenced_by_count"] == 1
    assert second["api_endpoints"] == []


def test_preserves_nested_functions_on_function_details(tmp_path):
    (tmp_path / "runner.py").write_text(
        "def outer():\n    def inner_runner():\n        return 1\n    return inner_runner\n",
        encoding="utf-8",
    )

    report = {
        "summary": {"languages": {"Python": 1}},
        "code_analysis": [
            {
                "path": "runner.py",
                "functions": [
                    {
                        "name": "outer",
                        "line": 1,
                        "end_line": 4,
                        "async": False,
                        "parameters": [],
                        "decorators": [],
                        "nested_functions": ["inner_runner", "", 123, "helper"],
                    }
                ],
                "classes": [],
                "imports": [],
            }
        ],
    }

    context = build_context(tmp_path, report)
    fn_detail = context["candidate_files"][0]["function_details"][0]

    assert fn_detail["nested_functions"] == ["inner_runner", "helper"]


def test_scoring_uses_connectivity_and_endpoints_with_deterministic_ordering(tmp_path):
    code_analysis = []
    # Create 14 files so max_files=12 truncation and (-score, path) tie-breaking are exercised.
    for idx in range(14):
        name = f"file_{idx:02d}.py"
        (tmp_path / name).write_text("x = 1\n", encoding="utf-8")
        entry = {
            "path": name,
            "functions": [],
            "classes": [],
            "imports": [],
            "local_dependencies": [],
            "referenced_by_count": 0,
        }
        if idx == 13:
            # 1 endpoint (+2) + 2 local_dependencies (+2) + referenced_by_count=2 (+4) = 8
            entry["local_dependencies"] = ["file_00.py", "file_01.py"]
            entry["referenced_by_count"] = 2
        elif idx == 12:
            # referenced_by_count capped at 5 -> 5 * 2 = 10
            entry["referenced_by_count"] = 9
        elif idx == 11:
            # local_dependencies capped at 5 -> 5
            entry["local_dependencies"] = [f"file_{i:02d}.py" for i in range(7)]
        code_analysis.append(entry)

    report = {
        "summary": {"languages": {"Python": 14}},
        "api_endpoints": [
            {
                "path": "/ping",
                "method": "GET",
                "handler_symbol": "ping",
                "file_path": "file_13.py",
                "line": 1,
            }
        ],
        "code_analysis": code_analysis,
    }

    context = build_context(tmp_path, report, max_files=12)
    candidates = context["candidate_files"]

    assert len(candidates) == 12
    # Top 3 ordered strictly by descending score: file_12 (10), file_13 (8), file_11 (5).
    assert [c["path"] for c in candidates[:3]] == ["file_12.py", "file_13.py", "file_11.py"]
    assert [c["score"] for c in candidates[:3]] == [10, 8, 5]
    # Remaining 9 tied at score=0 are ordered deterministically by ascending path.
    assert [c["path"] for c in candidates[3:]] == [f"file_{i:02d}.py" for i in range(9)]


def test_read_source_file_rejects_symlink_or_out_of_root(tmp_path, monkeypatch):
    source_file = tmp_path / "service.py"
    source_file.write_text("def ok():\n    return 1\n", encoding="utf-8")

    monkeypatch.setattr(
        "repoforge.task_generation.context_builder.is_within_root",
        lambda *_args, **_kwargs: False,
    )

    assert _read_source_file(tmp_path, "service.py") == ""

    report = {
        "summary": {"languages": {"Python": 1}},
        "code_analysis": [
            {
                "path": "service.py",
                "functions": [{"name": "ok"}],
                "classes": [],
                "imports": [],
            }
        ],
    }
    context = build_context(tmp_path, report)
    assert context["candidate_files"] == []
