
from pathlib import Path

from repoforge.intelligence.ast_analyzer import (
    PythonASTAnalyzer,
    analyze_python_repository,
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

    function = next(
        item
        for item in result["functions"]
        if item["name"] == "calculate_score"
    )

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
