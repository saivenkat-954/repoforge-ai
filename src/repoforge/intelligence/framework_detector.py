import json
import re
import tomllib
from pathlib import Path

from repoforge.intelligence.file_discovery import MAX_FILE_SIZE, iter_repository_files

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

MANIFEST_FILENAMES = frozenset(
    {
        "requirements.txt",
        "package.json",
        "pyproject.toml",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
    }
)


def _relative_manifest_path(manifest_path: Path, root: Path) -> str:
    try:
        return manifest_path.relative_to(root).as_posix()
    except ValueError:
        return manifest_path.name


def _read_manifest_text(
    manifest_path: Path,
    root: Path,
    warnings: list[dict[str, str]],
) -> str | None:
    rel_path = _relative_manifest_path(manifest_path, root)
    try:
        if manifest_path.stat().st_size > MAX_FILE_SIZE:
            warnings.append(
                {"path": rel_path, "reason": "Manifest file exceeds analysis size limit"}
            )
            return None
        return manifest_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        warnings.append({"path": rel_path, "reason": str(error)})
        return None


def _extract_pep508_name(spec: object) -> str | None:
    if not isinstance(spec, str):
        return None
    match = re.match(r"^\s*([A-Za-z0-9_.-]+)", spec)
    return match.group(1).lower() if match else None


def _parse_requirements_txt(
    path: Path,
    root: Path,
    dependencies: set[str],
    warnings: list[dict[str, str]],
) -> None:
    content = _read_manifest_text(path, root, warnings)
    if content is None:
        return
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "-")):
            continue
        name = _extract_pep508_name(stripped)
        if name:
            dependencies.add(name)


def _parse_package_json(
    path: Path,
    root: Path,
    dependencies: set[str],
    warnings: list[dict[str, str]],
) -> None:
    content = _read_manifest_text(path, root, warnings)
    if content is None:
        return
    rel_path = _relative_manifest_path(path, root)
    try:
        data = json.loads(content)
    except json.JSONDecodeError as error:
        warnings.append({"path": rel_path, "reason": f"Malformed JSON: {error}"})
        return

    if not isinstance(data, dict):
        warnings.append({"path": rel_path, "reason": "Invalid package.json root: expected object"})
        return

    for group in ("dependencies", "devDependencies", "peerDependencies"):
        group_data = data.get(group)
        if group_data is None:
            continue
        if not isinstance(group_data, dict):
            warnings.append(
                {"path": rel_path, "reason": f"Invalid package.json {group}: expected object"}
            )
            continue
        for name in group_data:
            if isinstance(name, str) and name.strip():
                dependencies.add(name.strip().lower())


def _parse_pyproject_toml(
    path: Path,
    root: Path,
    dependencies: set[str],
    warnings: list[dict[str, str]],
) -> None:
    content = _read_manifest_text(path, root, warnings)
    if content is None:
        return
    rel_path = _relative_manifest_path(path, root)
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        warnings.append({"path": rel_path, "reason": f"Malformed TOML: {error}"})
        return

    if not isinstance(data, dict):
        warnings.append({"path": rel_path, "reason": "Invalid pyproject.toml root: expected table"})
        return

    project = data.get("project")
    if isinstance(project, dict):
        project_deps = project.get("dependencies")
        if isinstance(project_deps, list):
            for dep in project_deps:
                name = _extract_pep508_name(dep)
                if name:
                    dependencies.add(name)
        opt_deps = project.get("optional-dependencies")
        if isinstance(opt_deps, dict):
            for group_deps in opt_deps.values():
                if isinstance(group_deps, list):
                    for dep in group_deps:
                        name = _extract_pep508_name(dep)
                        if name:
                            dependencies.add(name)

    dep_groups = data.get("dependency-groups")
    if isinstance(dep_groups, dict):
        for group_deps in dep_groups.values():
            if isinstance(group_deps, list):
                for dep in group_deps:
                    name = _extract_pep508_name(dep)
                    if name:
                        dependencies.add(name)

    tool = data.get("tool")
    if isinstance(tool, dict):
        poetry = tool.get("poetry")
        if isinstance(poetry, dict):
            poetry_deps = poetry.get("dependencies")
            if isinstance(poetry_deps, dict):
                for name in poetry_deps:
                    if isinstance(name, str) and name.strip().lower() != "python":
                        dependencies.add(name.strip().lower())


def _parse_go_mod(
    path: Path,
    root: Path,
    dependencies: set[str],
    warnings: list[dict[str, str]],
) -> None:
    content = _read_manifest_text(path, root, warnings)
    if content is None:
        return
    in_require_block = False
    for line in content.splitlines():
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
            if module_path.rsplit("/", 1)[-1].startswith("v") and module_path.count("/") >= 3:
                dependencies.add(module_path.rsplit("/", 1)[0])


def _parse_pom_xml(
    path: Path,
    root: Path,
    dependencies: set[str],
    warnings: list[dict[str, str]],
) -> None:
    content = _read_manifest_text(path, root, warnings)
    if content is None:
        return
    for match in re.finditer(
        r"<(?:groupId|artifactId)>\s*([^<\s]+)\s*</(?:groupId|artifactId)>",
        content.lower(),
        re.IGNORECASE,
    ):
        dependencies.add(match.group(1).lower())


def _parse_gradle(
    path: Path,
    root: Path,
    dependencies: set[str],
    warnings: list[dict[str, str]],
) -> None:
    content = _read_manifest_text(path, root, warnings)
    if content is None:
        return
    for match in re.finditer(
        r"""['"]([a-z0-9_.-]+:[a-z0-9_.-]+)(?::[^'"]+)?['"]""",
        content.lower(),
    ):
        coord = match.group(1)
        dependencies.add(coord)
        group_id, artifact_id = coord.split(":", 1)
        dependencies.add(group_id)
        dependencies.add(artifact_id)


def _load_dependencies_with_warnings(root: Path) -> tuple[set[str], list[dict[str, str]]]:
    dependencies: set[str] = set()
    warnings: list[dict[str, str]] = []
    resolved_root = root.resolve()

    for path in iter_repository_files(resolved_root):
        name = path.name
        if name not in MANIFEST_FILENAMES:
            continue
        if name == "requirements.txt":
            _parse_requirements_txt(path, resolved_root, dependencies, warnings)
        elif name == "package.json":
            _parse_package_json(path, resolved_root, dependencies, warnings)
        elif name == "pyproject.toml":
            _parse_pyproject_toml(path, resolved_root, dependencies, warnings)
        elif name == "go.mod":
            _parse_go_mod(path, resolved_root, dependencies, warnings)
        elif name == "pom.xml":
            _parse_pom_xml(path, resolved_root, dependencies, warnings)
        elif name in {"build.gradle", "build.gradle.kts"}:
            _parse_gradle(path, resolved_root, dependencies, warnings)

    return dependencies, warnings


def load_dependencies(root: Path) -> set[str]:
    dependencies, _ = _load_dependencies_with_warnings(root)
    return dependencies


def detect_frameworks(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    dependencies, warnings = _load_dependencies_with_warnings(root)

    detected = sorted(
        {framework for package, framework in FRAMEWORKS.items() if package in dependencies}
    )

    return {
        "dependencies": sorted(dependencies),
        "frameworks": detected,
        "manifest_warnings": warnings,
    }
