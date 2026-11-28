
from repoforge.analyzer import analyze_repository


def test_full_repository_analysis(tmp_path):
    (tmp_path / "main.py").write_text(
        """
from fastapi import FastAPI

app = FastAPI()

@app.get("/users")
def get_users():
    return []
""",
        encoding="utf-8",
    )

    (tmp_path / "requirements.txt").write_text(
        "fastapi>=0.100",
        encoding="utf-8",
    )

    (tmp_path / "tests").mkdir()

    (tmp_path / "tests" / "test_main.py").write_text(
        "def test_example(): pass",
        encoding="utf-8",
    )

    report = analyze_repository(str(tmp_path))

    assert report["repository"] == tmp_path.name
    assert report["summary"]["python_files"] == 2
    assert report["summary"]["functions"] == 2
    assert "FastAPI" in report["frameworks"]
    assert report["testing"]["test_files"]
