
from pathlib import Path

from repoforge.intelligence.ast_analyzer import (
    PythonASTAnalyzer,
    analyze_python_repository,
)


def test_detects_functions_and_classes(tmp_path):
    source = """
class UserService:
    def get_user(self, user_id):
        return user_id

def authenticate(token):
    return token
"""

    file = tmp_path / "app.py"
    file.write_text(source, encoding="utf-8")

    result = PythonASTAnalyzer().analyze_file(file)

    assert "authenticate" in [
        item["name"] for item in result["functions"]
    ]

    assert result["classes"][0]["name"] == "UserService"

    assert "get_user" in result["classes"][0]["methods"]


def test_detects_imports(tmp_path):
    file = tmp_path / "app.py"

    file.write_text(
        "import os\nfrom pathlib import Path\n",
        encoding="utf-8",
    )

    result = PythonASTAnalyzer().analyze_file(file)

    assert "os" in result["imports"]
    assert "pathlib" in result["imports"]


def test_handles_invalid_python(tmp_path):
    file = tmp_path / "broken.py"

    file.write_text(
        "def broken(:\n",
        encoding="utf-8",
    )

    result = PythonASTAnalyzer().analyze_file(file)

    assert len(result["errors"]) > 0


def test_repository_analysis(tmp_path):
    (tmp_path / "main.py").write_text(
        "def hello(): return 'world'",
        encoding="utf-8",
    )

    result = analyze_python_repository(str(tmp_path))

    assert result["total_python_files"] == 1
    assert result["total_functions"] == 1
