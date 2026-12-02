import pytest

from repoforge.analyzer import analyze_repository
from repoforge.intelligence.file_discovery import MAX_FILE_SIZE


def test_analyze_repository_rejects_invalid_or_file_path(tmp_path):
    with pytest.raises(ValueError, match="Invalid repository directory"):
        analyze_repository(str(tmp_path / "missing-repo"))

    file_path = tmp_path / "not_a_dir.py"
    file_path.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid repository directory"):
        analyze_repository(file_path)


def test_analyze_repository_returns_expected_structure(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hi {name}'\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "util.js").write_text(
        "export function add(a, b) {\n  return a + b;\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text(
        "def test_greet():\n    assert True\n",
        encoding="utf-8",
    )
    (tmp_path / "requirements.txt").write_text("fastapi>=0.110\npytest>=8.0\n", encoding="utf-8")

    report = analyze_repository(tmp_path)

    expected_keys = {
        "repository",
        "summary",
        "frameworks",
        "dependencies",
        "testing",
        "architecture",
        "code_analysis",
        "unsupported_analysis",
        "manifest_warnings",
        "config_files",
    }
    assert expected_keys.issubset(report.keys())
    assert report["repository"] == tmp_path.name
    assert report["summary"]["total_files"] == 4
    assert report["summary"]["python_files"] == 2
    assert report["summary"]["analyzed_files"] == 3
    assert report["summary"]["functions"] == 3
    assert report["summary"]["classes"] == 0
    assert "FastAPI" in report["frameworks"]
    assert "Pytest" in report["frameworks"]
    assert "fastapi" in report["dependencies"]
    assert report["testing"]["test_files"] == ["tests/test_app.py"]
    assert report["architecture"]["has_src"] is True
    assert report["architecture"]["has_tests"] is True
    assert report["config_files"] == ["requirements.txt"]
    assert report["unsupported_analysis"] == []
    assert report["manifest_warnings"] == []


def test_analyze_repository_aggregates_unsupported_analysis_and_manifest_warnings(tmp_path):
    (tmp_path / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    (tmp_path / "unbalanced.js").write_text(
        "function fail(a) {\n  return a;\n",
        encoding="utf-8",
    )
    (tmp_path / "huge.go").write_text(
        "package main\n// " + ("a" * (MAX_FILE_SIZE + 10)),
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text("{invalid json", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        "# " + ("b" * (MAX_FILE_SIZE + 10)),
        encoding="utf-8",
    )

    report = analyze_repository(tmp_path)

    unsupported_by_path = {item["path"]: item for item in report["unsupported_analysis"]}
    assert "broken.py" in unsupported_by_path
    assert unsupported_by_path["broken.py"]["language"] == "Python"
    assert "unbalanced.js" in unsupported_by_path
    assert unsupported_by_path["unbalanced.js"]["language"] == "JavaScript"
    assert "Unbalanced braces" in unsupported_by_path["unbalanced.js"]["reason"]
    assert "huge.go" in unsupported_by_path
    assert unsupported_by_path["huge.go"]["language"] == "Go"
    assert "exceeds analysis size limit" in unsupported_by_path["huge.go"]["reason"]

    warnings_by_path = {item["path"]: item["reason"] for item in report["manifest_warnings"]}
    assert "package.json" in warnings_by_path
    assert "Malformed JSON" in warnings_by_path["package.json"]
    assert "pyproject.toml" in warnings_by_path
    assert "exceeds analysis size limit" in warnings_by_path["pyproject.toml"]


def test_analyze_repository_separates_functions_and_methods_and_populates_graph_and_apis(tmp_path):
    (tmp_path / "go.mod").write_text("module example.com/demo\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "helpers.py").write_text(
        "def helper():\n    return 1\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / "service.py").write_text(
        "import json\n"
        "from .helpers import helper\n\n"
        "def top_level():\n"
        "    return helper()\n\n"
        "class OrderService:\n"
        '    @app.get("/orders")\n'
        "    def list_orders(self):\n"
        "        return []\n",
        encoding="utf-8",
    )
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "utils.js").write_text(
        "export function formatId(id) {\n  return String(id);\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "web" / "routes.js").write_text(
        'import { formatId } from "./utils";\n'
        'import express from "express";\n'
        "export function registerRoutes(app) {\n"
        '  app.get("/items", () => formatId(1));\n'
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "handler.go").write_text(
        "package api\nfunc Handle() {}\n",
        encoding="utf-8",
    )
    (tmp_path / "main.go").write_text(
        "package main\n"
        'import (\n  "fmt"\n  "example.com/demo/api"\n)\n'
        "func main() {\n"
        '  r.GET("/ping", api.Handle)\n'
        "}\n",
        encoding="utf-8",
    )

    report = analyze_repository(tmp_path)

    # Python: top_level (1) + helper (1) = 2; JS: formatId (1) + registerRoutes (1) = 2;
    # Go: Handle (1) + main (1) = 2 -> total 6 functions; OrderService.list_orders -> 1 method.
    assert report["summary"]["functions"] == 6
    assert report["summary"]["methods"] == 1
    assert report["summary"]["classes"] == 1

    by_path = {item["path"]: item for item in report["code_analysis"]}
    assert by_path["pkg/service.py"]["local_dependencies"] == ["pkg/helpers.py"]
    assert by_path["pkg/helpers.py"]["referenced_by_count"] == 1
    assert by_path["web/routes.js"]["local_dependencies"] == ["web/utils.js"]
    assert by_path["web/utils.js"]["referenced_by_count"] == 1
    assert by_path["main.go"]["local_dependencies"] == ["api/handler.go"]
    assert by_path["api/handler.go"]["referenced_by_count"] == 1

    assert report["api_analysis"]["total_endpoints"] == 3
    assert len(report["api_endpoints"]) == 3
    assert {(ep["method"], ep["path"], ep["file_path"]) for ep in report["api_endpoints"]} == {
        ("GET", "/orders", "pkg/service.py"),
        ("GET", "/items", "web/routes.js"),
        ("GET", "/ping", "main.go"),
    }
