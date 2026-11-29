import json
import re
import tomllib
from pathlib import Path

FRAMEWORKS = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "streamlit": "Streamlit",
    "sqlalchemy": "SQLAlchemy",
    "react": "React",
    "next": "Next.js",
    "express": "Express.js",
    "vue": "Vue.js",
    "angular": "Angular",
    "@angular/core": "Angular",
    "pytest": "Pytest",
    "github.com/gin-gonic/gin": "Gin",
    "github.com/labstack/echo": "Echo",
    "github.com/gofiber/fiber": "Fiber",
    "github.com/gorilla/mux": "Gorilla Mux",
    "org.springframework.boot": "Spring Boot",
    "spring-boot": "Spring Boot",
    "org.springframework": "Spring",
    "io.quarkus": "Quarkus",
    "io.micronaut": "Micronaut",
    "junit": "JUnit",
}


def load_dependencies(root: Path) -> set[str]:
    dependencies = set()

    requirements = root / "requirements.txt"

    if requirements.exists():
        for line in requirements.read_text(encoding="utf-8").splitlines():
            line = line.strip()

            if not line or line.startswith(("#", "-")):
                continue

            match = re.match(r"([A-Za-z0-9_.-]+)", line)

            if match:
                dependencies.add(match.group(1).lower())

    package_json = root / "package.json"

    if package_json.exists():
        try:
            data = json.loads(package_json.read_text(encoding="utf-8"))

            for group in (
                "dependencies",
                "devDependencies",
            ):
                dependencies.update(name.lower() for name in data.get(group, {}))

        except (json.JSONDecodeError, OSError):
            pass

    pyproject = root / "pyproject.toml"

    if pyproject.exists():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))

            project = data.get("project", {})

            for dependency in project.get("dependencies", []):
                match = re.match(r"([A-Za-z0-9_.-]+)", dependency)

                if match:
                    dependencies.add(match.group(1).lower())

        except (tomllib.TOMLDecodeError, OSError):
            pass

    go_mod = root / "go.mod"

    if go_mod.exists():
        try:
            in_require_block = False
            for line in go_mod.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("//"):
                    continue
                if stripped.startswith("require ("):
                    in_require_block = True
                    continue
                if in_require_block and stripped == ")":
                    in_require_block = False
                    continue
                if stripped.startswith("require "):
                    stripped = stripped[len("require ") :].strip()
                elif not in_require_block:
                    continue

                module_path = stripped.split()[0].lower()
                if module_path:
                    dependencies.add(module_path)
                    # Also match versioned module suffixes like /v4
                    if (
                        module_path.rsplit("/", 1)[-1].startswith("v")
                        and module_path.count("/") >= 3
                    ):
                        dependencies.add(module_path.rsplit("/", 1)[0])
        except OSError:
            pass

    pom_xml = root / "pom.xml"

    if pom_xml.exists():
        try:
            pom_text = pom_xml.read_text(encoding="utf-8").lower()
            for match in re.finditer(
                r"<(?:groupId|artifactId)>\s*([^<\s]+)\s*</(?:groupId|artifactId)>",
                pom_text,
                re.IGNORECASE,
            ):
                dependencies.add(match.group(1).lower())
        except OSError:
            pass

    for gradle_name in ("build.gradle", "build.gradle.kts"):
        gradle_file = root / gradle_name
        if gradle_file.exists():
            try:
                gradle_text = gradle_file.read_text(encoding="utf-8").lower()
                for match in re.finditer(
                    r"""['"]([a-z0-9_.-]+:[a-z0-9_.-]+)(?::[^'"]+)?['"]""", gradle_text
                ):
                    coord = match.group(1)
                    dependencies.add(coord)
                    group_id, artifact_id = coord.split(":", 1)
                    dependencies.add(group_id)
                    dependencies.add(artifact_id)
            except OSError:
                pass

    return dependencies


def detect_frameworks(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    dependencies = load_dependencies(root)

    detected = sorted(
        {framework for package, framework in FRAMEWORKS.items() if package in dependencies}
    )

    return {
        "dependencies": sorted(dependencies),
        "frameworks": detected,
    }
