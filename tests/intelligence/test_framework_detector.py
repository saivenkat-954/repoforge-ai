
import json

from repoforge.intelligence.framework_detector import (
    detect_frameworks,
)


def test_detects_python_frameworks(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "fastapi>=0.100\npytest>=7.0\n",
        encoding="utf-8",
    )

    result = detect_frameworks(str(tmp_path))

    assert "FastAPI" in result["frameworks"]
    assert "Pytest" in result["frameworks"]


def test_detects_javascript_frameworks(tmp_path):
    package = {
        "dependencies": {
            "react": "^19.0.0",
            "next": "^15.0.0",
        }
    }

    (tmp_path / "package.json").write_text(
        json.dumps(package),
        encoding="utf-8",
    )

    result = detect_frameworks(str(tmp_path))

    assert "React" in result["frameworks"]
    assert "Next.js" in result["frameworks"]
