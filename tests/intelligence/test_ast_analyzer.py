from repoforge.intelligence.ast_analyzer import (
    PythonASTAnalyzer,
)


def test_extracts_function_implementation_metadata(tmp_path):
    source = '''
def calculate_score(value: int, multiplier: float = 2.0) -> float:
    """Calculate a weighted score."""
    return value * multiplier
'''

    file = tmp_path / "scorer.py"
    file.write_text(source, encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(file)

    function = next(item for item in result["functions"] if item["name"] == "calculate_score")

    assert function["parameters"] == ["value", "multiplier"]
    assert function["return_annotation"] == "float"
    assert function["docstring"] == "Calculate a weighted score."
    assert function["line"] == 2
    assert function["end_line"] is not None


def test_extracts_function_decorators(tmp_path):
    source = '''
@property
def user_name(self) -> str:
    """Return the user's name."""
    return "Venkat"
'''

    file = tmp_path / "user.py"
    file.write_text(source, encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(file)

    function = result["functions"][0]

    assert "property" in function["decorators"]


def test_extracts_class_metadata(tmp_path):
    source = '''
class UserService(BaseService):
    """Manage user operations."""

    def get_user(self, user_id: int):
        return user_id
'''

    file = tmp_path / "service.py"
    file.write_text(source, encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(file)

    cls = result["classes"][0]

    assert cls["name"] == "UserService"
    assert cls["bases"] == ["BaseService"]
    assert cls["docstring"] == "Manage user operations."
    assert "get_user" in cls["methods"]
    assert cls["method_details"][0]["parameters"] == [
        "self",
        "user_id",
    ]


def test_ast_analyzer_rejects_oversized_file(tmp_path):
    from repoforge.intelligence.ast_analyzer import MAX_FILE_SIZE

    big_file = tmp_path / "huge.py"
    big_file.write_text("# " + ("x" * (MAX_FILE_SIZE + 10)), encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(big_file)

    assert result["errors"] == ["File exceeds analysis size limit"]
    assert result["functions"] == []
    assert result["classes"] == []


def test_ast_analyzer_captures_syntax_error(tmp_path):
    bad_file = tmp_path / "broken.py"
    bad_file.write_text("def broken(:\n    pass\n", encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(bad_file)

    assert len(result["errors"]) == 1
    assert result["functions"] == []


def test_ast_analyzer_handles_non_utf8_bytes_cleanly(tmp_path):
    latin_file = tmp_path / "non_utf8.py"
    latin_file.write_bytes(b"# comment with invalid utf8: \xff\xfe\ndef ok(x):\n    return x\n")

    result = PythonASTAnalyzer().analyze_file(latin_file)

    assert result["errors"] == []
    assert [f["name"] for f in result["functions"]] == ["ok"]


def test_ast_analyzer_extracts_relative_imports_async_and_varargs(tmp_path):
    source = """
from . import sibling
from ..core.utils import helper

async def fetch(a, /, b, *args, kw_only=1, **kwargs):
    return a, b
"""
    file = tmp_path / "async_mod.py"
    file.write_text(source, encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(file)

    assert result["errors"] == []
    assert "core.utils" in result["imports"]
    assert len(result["functions"]) == 1
    func = result["functions"][0]
    assert func["name"] == "fetch"
    assert func["async"] is True
    assert func["parameters"] == ["a", "b", "kw_only", "*args", "**kwargs"]


def test_analyze_python_repository_validation_and_ignored_dirs(tmp_path):
    import pytest

    from repoforge.intelligence.ast_analyzer import analyze_python_repository

    with pytest.raises(ValueError, match="Invalid repository directory"):
        analyze_python_repository(str(tmp_path / "nonexistent"))

    file_path = tmp_path / "single.py"
    file_path.write_text("def f(): pass\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid repository directory"):
        analyze_python_repository(str(file_path))

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def main(): pass\n", encoding="utf-8")
    for ignored in (".venv", "node_modules", "__pycache__", "build", "dist"):
        d = repo / ignored
        d.mkdir()
        (d / "ignored.py").write_text("def skip(): pass\n", encoding="utf-8")

    report = analyze_python_repository(str(repo))

    assert report["total_python_files"] == 1
    assert report["total_functions"] == 1
    assert [item["path"] for item in report["files"]] == ["src/app.py"]


def test_ast_analyzer_separates_module_functions_methods_and_nested(tmp_path):
    source = """
def top_sync():
    def inner_sync():
        return 1
    return inner_sync()

async def top_async():
    async def inner_async():
        return 2
    return await inner_async()

class Worker:
    def run(self):
        def inner_in_method():
            return 3
        return inner_in_method()

    async def async_run(self):
        return 4
"""
    file_path = tmp_path / "mixed.py"
    file_path.write_text(source, encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(file_path)

    assert [fn["name"] for fn in result["functions"]] == ["top_sync", "top_async"]
    assert result["functions"][0]["nested_functions"] == ["inner_sync"]
    assert result["functions"][1]["nested_functions"] == ["inner_async"]
    assert result["classes"][0]["methods"] == ["run", "async_run"]
    assert result["classes"][0]["method_details"][0]["nested_functions"] == ["inner_in_method"]
    assert result["classes"][0]["method_details"][1]["nested_functions"] == []


def test_analyze_python_repository_reports_functions_and_methods_separately(tmp_path):
    from repoforge.intelligence.ast_analyzer import analyze_python_repository

    (tmp_path / "mod.py").write_text(
        "def module_fn():\n"
        "    def nested_fn():\n"
        "        return 1\n"
        "    return nested_fn()\n\n"
        "class Service:\n"
        "    def first_method(self):\n"
        "        return 1\n"
        "    async def second_method(self):\n"
        "        return 2\n",
        encoding="utf-8",
    )

    report = analyze_python_repository(str(tmp_path))

    assert report["total_python_files"] == 1
    assert report["total_classes"] == 1
    assert report["total_functions"] == 1
    assert report["total_methods"] == 2


def test_ast_analyzer_import_details_and_containment(tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")

    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    (repo / "core" / "utils.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (repo / "pkg").mkdir()
    (repo / "pkg" / "sibling.py").write_text("VALUE = 2\n", encoding="utf-8")
    target = repo / "pkg" / "sub.py"
    target.write_text(
        "import json\n"
        "from . import sibling\n"
        "from ..core.utils import helper\n"
        "from ....outside import SECRET\n",
        encoding="utf-8",
    )

    result = PythonASTAnalyzer().analyze_file(target, repo_root=repo)

    assert "sibling" in result["imports"]
    assert "core.utils" in result["imports"]

    details = result["import_details"]
    by_key = {(d["module"], tuple(d["names"]), d["level"]): d for d in details}

    ext = by_key[("json", ("json",), 0)]
    assert ext["is_relative"] is False
    assert ext["resolved_path"] is None

    sib = by_key[(None, ("sibling",), 1)]
    assert sib["is_relative"] is True
    assert sib["resolved_path"] == "pkg/sibling.py"

    core_imp = by_key[("core.utils", ("helper",), 2)]
    assert core_imp["is_relative"] is True
    assert core_imp["resolved_path"] == "core/utils.py"

    escaped = by_key[("outside", ("SECRET",), 4)]
    assert escaped["is_relative"] is True
    assert escaped["resolved_path"] is None
