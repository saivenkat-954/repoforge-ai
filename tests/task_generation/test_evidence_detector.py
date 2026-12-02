import time

from repoforge.intelligence.file_discovery import MAX_FILE_SIZE
from repoforge.task_generation.evidence_detector import (
    _resolve_analysis_source,
    detect_category_evidence,
)


def test_does_not_treat_existing_function_as_feature_opportunity():
    candidate = {
        "source_excerpt": "def calculate_total(items):\n    return sum(items)\n",
        "function_details": [
            {
                "name": "calculate_total",
                "line": 1,
                "end_line": 2,
                "parameters": ["items"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert not any(item["category"] == "feature" for item in findings)


def test_detects_incomplete_implementation_marker():
    candidate = {
        "source_excerpt": (
            "def process_data(data):\n    # TODO: implement validation\n    return data\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "bug_fix"
        and item["evidence_type"] == "incomplete_implementation_marker"
        for item in findings
    )


def test_detects_large_function_for_refactoring():
    candidate = {
        "source_excerpt": "def process():\n    pass\n",
        "function_details": [
            {
                "name": "process",
                "line": 1,
                "end_line": 60,
                "parameters": ["a", "b"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(item["category"] == "refactoring" for item in findings)


def test_detects_api_route_decorator():
    candidate = {
        "source_excerpt": "@app.get('/users')\ndef get_users():\n    pass\n",
        "function_details": [
            {
                "name": "get_users",
                "line": 2,
                "end_line": 3,
                "parameters": [],
                "decorators": ["app.get('/users')"],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "api" and item["target_symbol"] == "get_users" for item in findings
    )


def test_generic_request_variable_is_not_a_security_finding():
    candidate = {
        "source_excerpt": ("def process(request):\n    return request.data\n"),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert not any(item["category"] == "security" for item in findings)


def test_detects_nested_loops_as_performance_signal():
    candidate = {
        "source_excerpt": (
            "def compare(items, values):\n"
            "    for item in items:\n"
            "        for value in values:\n"
            "            print(item, value)\n"
        ),
        "function_details": [
            {
                "name": "compare",
                "line": 1,
                "end_line": 4,
                "parameters": ["items", "values"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "performance"
        and item["evidence_type"] == "nested_loop"
        and item["target_symbol"] == "compare"
        for item in findings
    )


def test_does_not_invent_feature_security_or_performance_findings():
    candidate = {
        "source_excerpt": ("def add(a, b):\n    return a + b\n"),
        "function_details": [
            {
                "name": "add",
                "line": 1,
                "end_line": 2,
                "parameters": ["a", "b"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    categories = {item["category"] for item in findings}

    assert "feature" not in categories
    assert "security" not in categories
    assert "performance" not in categories
    assert "api" not in categories


def test_detects_untrusted_input_reaching_open():
    candidate = {
        "source_excerpt": (
            "def read_user_file(request):\n"
            "    filename = request.filename\n"
            "    with open(filename) as handle:\n"
            "        return handle.read()\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "security" and item["evidence_type"] == "untrusted_file_path"
        for item in findings
    )


def test_does_not_flag_constant_file_path_as_security():
    candidate = {
        "source_excerpt": (
            "from pathlib import Path\n"
            "def read_config():\n"
            "    return Path('config.json').read_text()\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert not any(
        item["category"] == "security" and item["evidence_type"] == "untrusted_file_path"
        for item in findings
    )


def test_detects_database_execute_as_review_signal():
    candidate = {
        "source_excerpt": ("def load_user(cursor):\n    cursor.execute('SELECT * FROM users')\n"),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "security" and item["evidence_type"] == "database_operation"
        for item in findings
    )


def test_detects_method_complexity_and_route_decorator_on_class_method_details():
    candidate = {
        "path": "src/service.py",
        "source_excerpt": (
            "class OrderController:\n"
            '    @router.post("/orders")\n'
            "    def create_order(self, a, b, c, d, e, f):\n"
            "        return a\n"
        ),
        "function_details": [],
        "class_details": [
            {
                "name": "OrderController",
                "methods": ["create_order"],
                "method_details": [
                    {
                        "name": "create_order",
                        "line": 3,
                        "end_line": 60,
                        "parameters": ["self", "a", "b", "c", "d", "e", "f"],
                        "decorators": ['router.post("/orders")'],
                    }
                ],
            }
        ],
    }

    findings = detect_category_evidence(candidate)

    route_finding = next(
        item
        for item in findings
        if item["category"] == "api" and item["evidence_type"] == "route_decorator"
    )
    assert route_finding["target_symbol"] == "create_order"
    assert route_finding["confidence"] == 0.85
    assert route_finding["source_path"] == "src/service.py"

    complexity_finding = next(
        item
        for item in findings
        if item["category"] == "refactoring"
        and item["evidence_type"] == "function_complexity_indicator"
    )
    assert complexity_finding["target_symbol"] == "create_order"
    assert complexity_finding["confidence"] == 0.70
    assert set(complexity_finding.keys()) == {
        "category",
        "evidence_type",
        "target_symbol",
        "source_path",
        "rationale",
        "confidence",
        "evidence_items",
    }


def test_preserves_nested_function_inner_runner_evidence():
    candidate = {
        "path": "src/runner.py",
        "source_excerpt": (
            "def outer():\n"
            "    def inner_runner(cursor):\n"
            "        # TODO: parameterize query\n"
            "        cursor.execute('SELECT * FROM jobs')\n"
            "    return inner_runner\n"
        ),
        "function_details": [
            {
                "name": "outer",
                "line": 1,
                "end_line": 5,
                "parameters": [],
                "decorators": [],
                "nested_functions": ["inner_runner"],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "bug_fix"
        and item["evidence_type"] == "incomplete_implementation_marker"
        and item["target_symbol"] == "inner_runner"
        for item in findings
    )
    assert any(
        item["category"] == "security"
        and item["evidence_type"] == "database_operation"
        and item["target_symbol"] == "inner_runner"
        and item["confidence"] == 0.70
        for item in findings
    )


def test_non_python_consumes_precomputed_api_endpoints_without_rescanning(monkeypatch):
    def _fail_if_called(*_args, **_kwargs):
        raise AssertionError("detect_non_python_route_lines should not be called")

    monkeypatch.setattr(
        "repoforge.task_generation.evidence_detector.detect_non_python_route_lines",
        _fail_if_called,
    )

    candidate = {
        "path": "src/routes.ts",
        "language": "TypeScript",
        "source_excerpt": "export function createItem() { return true; }\n",
        "function_details": [{"name": "createItem", "line": 1, "end_line": 1, "parameters": []}],
        "class_details": [],
        "api_endpoints": [
            {
                "path": "/items",
                "method": "POST",
                "handler_symbol": "createItem",
                "file_path": "src/routes.ts",
                "line": 1,
            }
        ],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "api"
        and item["evidence_type"] == "route_handler_heuristic"
        and item["target_symbol"] == "createItem"
        and "POST /items" in item["evidence_items"]
        for item in findings
    )
    assert any(
        item["category"] == "feature"
        and item["evidence_type"] == "api_extension_point"
        and item["target_symbol"] == "createItem"
        for item in findings
    )


def test_non_python_falls_back_to_route_line_scan_when_api_endpoints_absent():
    candidate = {
        "path": "src/server.js",
        "language": "JavaScript",
        "source_excerpt": (
            'function registerRoutes(app) {\n    app.get("/health", healthCheck);\n}\n'
        ),
        "function_details": [
            {"name": "registerRoutes", "line": 1, "end_line": 3, "parameters": ["app"]}
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "api"
        and item["evidence_type"] == "route_handler_heuristic"
        and item["target_symbol"] == "registerRoutes"
        for item in findings
    )
    assert any(
        item["category"] == "feature"
        and item["evidence_type"] == "api_extension_point"
        and item["target_symbol"] == "registerRoutes"
        for item in findings
    )


def test_adversarial_unclosed_block_comment_in_non_python_completes_fast():
    # >500KB of unclosed block comment openers to verify linear-time regex behavior.
    adversarial_source = "/* " * 180_000
    assert len(adversarial_source) > 500_000

    candidate = {
        "path": "src/adversarial.ts",
        "language": "TypeScript",
        "source_excerpt": adversarial_source,
        "function_details": [],
        "class_details": [],
    }

    start = time.perf_counter()
    findings = detect_category_evidence(candidate)
    elapsed = time.perf_counter() - start

    assert elapsed < 0.5
    assert isinstance(findings, list)


def test_evidence_grounded_feature_extension_opportunities_and_no_fabrication():
    candidate = {
        "path": "src/service.py",
        "source_excerpt": (
            "class BaseHandler:\n"
            "    pass\n\n"
            "class OrderHandler(BaseHandler):\n"
            '    """Handle order lifecycle events."""\n'
            "    def create(self):\n"
            "        return 1\n"
            "    def cancel(self):\n"
            "        return 2\n\n"
            "def outer():\n"
            "    def inner_runner():\n"
            "        return 1\n"
            "    return inner_runner\n"
        ),
        "function_details": [
            {
                "name": "outer",
                "line": 11,
                "end_line": 14,
                "parameters": [],
                "decorators": [],
                "nested_functions": ["inner_runner"],
            }
        ],
        "class_details": [
            {
                "name": "OrderHandler",
                "docstring": "Handle order lifecycle events.",
                "methods": ["create", "cancel"],
                "bases": ["BaseHandler"],
            },
            {
                "name": "_InternalOnly",
                "docstring": "Private helper.",
                "methods": ["run", "stop"],
                "bases": ["BaseHandler"],
            },
        ],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "feature"
        and item["evidence_type"] == "nested_helper_extension_point"
        and item["target_symbol"] == "outer"
        and "inner_runner" in item["evidence_items"][0]
        for item in findings
    )
    assert any(
        item["category"] == "feature"
        and item["evidence_type"] == "public_class_extension_point"
        and item["target_symbol"] == "OrderHandler"
        for item in findings
    )
    assert not any(item["target_symbol"] == "_InternalOnly" for item in findings)

    # Minimal file with undocumented single-method class and private helper must not fabricate.
    minimal = {
        "path": "src/minimal.py",
        "source_excerpt": "class Plain:\n    def run(self):\n        return 1\n",
        "function_details": [
            {
                "name": "_helper",
                "line": 1,
                "end_line": 1,
                "parameters": [],
                "decorators": [],
                "nested_functions": ["inner"],
            }
        ],
        "class_details": [{"name": "Plain", "docstring": None, "methods": ["run"], "bases": []}],
    }
    minimal_findings = detect_category_evidence(minimal)
    assert not any(item["category"] == "feature" for item in minimal_findings)


def test_resolve_analysis_source_rejects_unsafe_paths_and_caps_excerpt(tmp_path, monkeypatch):
    outside_file = tmp_path.parent / "secret_outside.py"
    outside_file.write_text("SECRET = 'leak'\n", encoding="utf-8")

    inside_file = tmp_path / "app.py"
    inside_file.write_text("VALUE = 42\n", encoding="utf-8")

    # Traversal and Windows-drive paths must not read outside files; fall back to excerpt.
    for unsafe_path in ("../secret_outside.py", "C:\\Windows\\System32\\drivers\\etc\\hosts"):
        text, err = _resolve_analysis_source(
            {
                "repository_path": str(tmp_path),
                "path": unsafe_path,
                "source_excerpt": "fallback = True",
            }
        )
        assert text == "fallback = True"
        assert err is None

    # Symlink / out-of-root containment failure must also fall back safely.
    monkeypatch.setattr(
        "repoforge.task_generation.evidence_detector.is_within_root",
        lambda *_args, **_kwargs: False,
    )
    text, err = _resolve_analysis_source(
        {
            "repository_path": str(tmp_path),
            "path": "app.py",
            "source_excerpt": "safe_fallback = 1",
        }
    )
    assert text == "safe_fallback = 1"
    assert err is None

    # Fallback source_excerpt is capped at MAX_FILE_SIZE.
    oversized_excerpt = "a" * (MAX_FILE_SIZE + 250)
    capped_text, capped_err = _resolve_analysis_source({"source_excerpt": oversized_excerpt})
    assert len(capped_text) == MAX_FILE_SIZE
    assert capped_err is None
