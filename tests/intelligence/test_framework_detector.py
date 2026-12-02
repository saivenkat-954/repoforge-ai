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


def test_detects_pyproject_optional_groups_poetry_and_package_peer_deps(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "demo"
dependencies = ["sqlalchemy>=2.0"]

[project.optional-dependencies]
api = ["fastapi>=0.110"]

[dependency-groups]
dev = ["pytest>=8.0"]

[tool.poetry.dependencies]
python = "^3.11"
flask = "^3.0"
""",
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        json.dumps({"peerDependencies": {"react": "^18.0.0", "express": "^4.18.0"}}),
        encoding="utf-8",
    )

    result = detect_frameworks(str(tmp_path))

    assert "SQLAlchemy" in result["frameworks"]
    assert "FastAPI" in result["frameworks"]
    assert "Pytest" in result["frameworks"]
    assert "Flask" in result["frameworks"]
    assert "React" in result["frameworks"]
    assert "Express.js" in result["frameworks"]
    assert "python" not in result["dependencies"]


def test_detects_nested_monorepo_manifests_and_ignores_node_modules(tmp_path):
    api_dir = tmp_path / "services" / "api"
    api_dir.mkdir(parents=True)
    (api_dir / "pyproject.toml").write_text(
        '[project]\nname = "api"\ndependencies = ["django>=5.0"]\n',
        encoding="utf-8",
    )

    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "package.json").write_text(
        json.dumps({"dependencies": {"vue": "^3.4.0"}}),
        encoding="utf-8",
    )

    ignored_pkg = tmp_path / "node_modules" / "pkg"
    ignored_pkg.mkdir(parents=True)
    (ignored_pkg / "package.json").write_text(
        json.dumps({"dependencies": {"angular": "^17.0.0"}}),
        encoding="utf-8",
    )

    result = detect_frameworks(str(tmp_path))

    assert "Django" in result["frameworks"]
    assert "Vue.js" in result["frameworks"]
    assert "Angular" not in result["frameworks"]
    assert "angular" not in result["dependencies"]


def test_handles_adversarial_and_oversized_manifests_with_warnings(tmp_path):
    from repoforge.intelligence.file_discovery import MAX_FILE_SIZE

    (tmp_path / "requirements.txt").write_bytes(b"\xff\xfeinvalid-utf8\nfastapi\n")

    bad_json_dir = tmp_path / "bad_json"
    bad_json_dir.mkdir()
    (bad_json_dir / "package.json").write_text("{not valid json", encoding="utf-8")

    bad_toml_dir = tmp_path / "bad_toml"
    bad_toml_dir.mkdir()
    (bad_toml_dir / "pyproject.toml").write_text("[project\nbroken = ", encoding="utf-8")

    weird_json_dir = tmp_path / "weird_json"
    weird_json_dir.mkdir()
    (weird_json_dir / "package.json").write_text(
        json.dumps(["unexpected", "list"]),
        encoding="utf-8",
    )

    weird_groups_dir = tmp_path / "weird_groups"
    weird_groups_dir.mkdir()
    (weird_groups_dir / "package.json").write_text(
        json.dumps({"dependencies": None, "devDependencies": ["not-a-dict"]}),
        encoding="utf-8",
    )

    weird_toml_dir = tmp_path / "weird_toml"
    weird_toml_dir.mkdir()
    (weird_toml_dir / "pyproject.toml").write_text(
        '[project]\ndependencies = [123, "pytest"]\n',
        encoding="utf-8",
    )

    huge_dir = tmp_path / "huge"
    huge_dir.mkdir()
    (huge_dir / "requirements.txt").write_text(
        "fastapi\n# " + ("x" * (MAX_FILE_SIZE + 50)),
        encoding="utf-8",
    )

    result = detect_frameworks(str(tmp_path))

    assert "Pytest" in result["frameworks"]
    warnings_by_path = {w["path"]: w["reason"] for w in result["manifest_warnings"]}
    assert "requirements.txt" in warnings_by_path
    assert "bad_json/package.json" in warnings_by_path
    assert "Malformed JSON" in warnings_by_path["bad_json/package.json"]
    assert "bad_toml/pyproject.toml" in warnings_by_path
    assert "Malformed TOML" in warnings_by_path["bad_toml/pyproject.toml"]
    assert "weird_json/package.json" in warnings_by_path
    assert "expected object" in warnings_by_path["weird_json/package.json"]
    assert "weird_groups/package.json" in warnings_by_path
    assert "expected object" in warnings_by_path["weird_groups/package.json"]
    assert "huge/requirements.txt" in warnings_by_path
    assert "exceeds analysis size limit" in warnings_by_path["huge/requirements.txt"]
