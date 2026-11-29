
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


def test_detects_go_and_java_frameworks(tmp_path):
    (tmp_path / "go.mod").write_text(
        "module example.com/app\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.1\n)\n",
        encoding="utf-8",
    )
    (tmp_path / "pom.xml").write_text(
        "<project><dependencies><dependency>"
        "<groupId>org.springframework.boot</groupId>"
        "<artifactId>spring-boot-starter-web</artifactId>"
        "</dependency></dependencies></project>",
        encoding="utf-8",
    )

    result = detect_frameworks(str(tmp_path))

    assert "Gin" in result["frameworks"]
    assert "Spring Boot" in result["frameworks"]
