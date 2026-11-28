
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
    "pytest": "Pytest",
}


def load_dependencies(root: Path) -> set[str]:
    dependencies = set()

    requirements = root / "requirements.txt"

    if requirements.exists():
        for line in requirements.read_text(
            encoding="utf-8"
        ).splitlines():

            line = line.strip()

            if not line or line.startswith(("#", "-")):
                continue

            match = re.match(r"([A-Za-z0-9_.-]+)", line)

            if match:
                dependencies.add(match.group(1).lower())

    package_json = root / "package.json"

    if package_json.exists():
        try:
            data = json.loads(
                package_json.read_text(encoding="utf-8")
            )

            for group in (
                "dependencies",
                "devDependencies",
            ):
                dependencies.update(
                    name.lower()
                    for name in data.get(group, {})
                )

        except (json.JSONDecodeError, OSError):
            pass

    pyproject = root / "pyproject.toml"

    if pyproject.exists():
        try:
            data = tomllib.loads(
                pyproject.read_text(encoding="utf-8")
            )

            project = data.get("project", {})

            for dependency in project.get("dependencies", []):
                match = re.match(r"([A-Za-z0-9_.-]+)", dependency)

                if match:
                    dependencies.add(match.group(1).lower())

        except (tomllib.TOMLDecodeError, OSError):
            pass

    return dependencies


def detect_frameworks(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    dependencies = load_dependencies(root)

    detected = sorted({
        framework
        for package, framework in FRAMEWORKS.items()
        if package in dependencies
    })

    return {
        "dependencies": sorted(dependencies),
        "frameworks": detected,
    }
