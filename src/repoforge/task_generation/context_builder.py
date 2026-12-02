from pathlib import Path
from typing import Any

from repoforge.intelligence.file_discovery import IGNORED_DIRS, is_within_root

IGNORED_DIRECTORIES = IGNORED_DIRS


EXTENSION_TO_LANGUAGE = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".go": "Go",
    ".java": "Java",
    ".c": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
}

SUPPORTED_SOURCE_EXTENSIONS = set(EXTENSION_TO_LANGUAGE.keys())


TEST_FILE_PATTERNS = (
    "test_",
    "_test.py",
    "_test.go",
    "_test.c",
    "_test.cpp",
    "_test.cc",
    "test.java",
    "tests.java",
    ".test.js",
    ".test.jsx",
    ".test.ts",
    ".test.tsx",
    ".test.go",
    ".test.java",
    ".spec.js",
    ".spec.jsx",
    ".spec.ts",
    ".spec.tsx",
)


def _is_safe_relative_path(relative_path: str) -> bool:
    """Reject absolute paths and paths that escape the repository."""

    path = Path(relative_path)

    if path.is_absolute() or ".." in path.parts:
        return False

    return True


def _is_test_file(relative_path: str) -> bool:
    """Identify test modules without classifying __init__.py as a test."""

    filename = Path(relative_path).name.lower()

    if filename == "__init__.py":
        return False

    return any(
        filename.startswith(pattern) or filename.endswith(pattern) for pattern in TEST_FILE_PATTERNS
    )


def _read_source_file(
    repository: Path,
    relative_path: str,
    max_chars: int = 12000,
) -> str:
    """Read a repository source file safely with a size limit."""

    if not _is_safe_relative_path(relative_path):
        return ""

    root = repository.resolve()
    candidate = root / relative_path

    if not is_within_root(candidate, root):
        return ""

    path = candidate.resolve()

    if any(part in IGNORED_DIRS for part in path.relative_to(root).parts):
        return ""

    if not path.is_file():
        return ""

    try:
        with path.open(
            "r",
            encoding="utf-8",
            errors="replace",
        ) as file:
            return file.read(max_chars)

    except OSError:
        return ""


def _get_names(items: list[Any]) -> list[str]:
    """Return names while supporting both AST records and legacy strings."""

    names: list[str] = []

    for item in items:
        raw_name: Any
        if isinstance(item, str):
            raw_name = item
        elif isinstance(item, dict):
            raw_name = item.get("name")
        else:
            continue

        if isinstance(raw_name, str) and raw_name:
            names.append(raw_name)

    return names


def _extract_function_details(
    functions: list[Any],
) -> list[dict[str, Any]]:
    """Preserve useful implementation metadata from AST function records."""

    details = []

    for function in functions:
        if not isinstance(function, dict):
            continue

        nested = function.get("nested_functions")
        entry: dict[str, Any] = {
            "name": function.get("name"),
            "line": function.get("line"),
            "end_line": function.get("end_line"),
            "async": function.get("async", False),
            "parameters": function.get("parameters", []),
            "return_annotation": function.get("return_annotation"),
            "docstring": function.get("docstring"),
            "decorators": function.get("decorators", []),
        }
        if isinstance(nested, list):
            entry["nested_functions"] = [item for item in nested if isinstance(item, str) and item]

        details.append(entry)

    return details


def _extract_class_details(
    classes: list[Any],
) -> list[dict[str, Any]]:
    """Preserve class structure and method-level AST metadata."""

    details = []

    for cls in classes:
        if not isinstance(cls, dict):
            continue

        details.append(
            {
                "name": cls.get("name"),
                "line": cls.get("line"),
                "end_line": cls.get("end_line"),
                "methods": cls.get("methods", []),
                "method_details": cls.get("method_details", []),
                "bases": cls.get("bases", []),
                "docstring": cls.get("docstring"),
            }
        )

    return details


def build_context(
    repository_path: str | Path,
    report: dict[str, Any],
    max_files: int = 12,
) -> dict[str, Any]:
    """
    Build repository-aware context from an intelligence report.

    Preserves legacy function/class name fields while exposing richer
    implementation and test evidence.
    """

    repository = Path(repository_path).resolve()

    if not repository.is_dir():
        raise ValueError("Repository path must be a valid directory")

    if isinstance(max_files, bool) or not isinstance(max_files, int) or max_files < 1:
        raise ValueError("max_files must be a positive integer")

    summary = report.get("summary", {})
    code_analysis = report.get("code_analysis", [])
    raw_api_endpoints = report.get("api_endpoints", [])
    api_endpoints = raw_api_endpoints if isinstance(raw_api_endpoints, list) else []
    raw_architecture = report.get("architecture", {})
    architecture = raw_architecture if isinstance(raw_architecture, dict) else {}

    endpoints_by_file: dict[str, list[dict[str, Any]]] = {}
    for ep in api_endpoints:
        if isinstance(ep, dict):
            ep_path = ep.get("file_path")
            if isinstance(ep_path, str) and ep_path:
                endpoints_by_file.setdefault(ep_path.replace("\\", "/"), []).append(ep)

    candidate_files = []
    test_files = []
    test_file_details = []

    for item in code_analysis:
        if not isinstance(item, dict):
            continue

        relative_path = item.get("path", "")

        if not isinstance(relative_path, str) or not relative_path:
            continue

        if not _is_safe_relative_path(relative_path):
            continue

        path = Path(relative_path)

        if any(part in IGNORED_DIRECTORIES for part in path.parts):
            continue

        source = _read_source_file(
            repository,
            relative_path,
        )

        if not source:
            continue

        functions = item.get("functions", [])
        classes = item.get("classes", [])
        imports = item.get("imports", [])

        if not isinstance(functions, list):
            functions = []

        if not isinstance(classes, list):
            classes = []

        if not isinstance(imports, list):
            imports = []

        function_names = _get_names(functions)
        class_names = _get_names(classes)

        function_details = _extract_function_details(functions)
        class_details = _extract_class_details(classes)

        # Collect genuine test modules and their implementation evidence.
        if _is_test_file(relative_path):
            test_files.append(relative_path)

            test_file_details.append(
                {
                    "path": relative_path,
                    "functions": function_names,
                    "classes": class_names,
                    "function_details": function_details,
                    "class_details": class_details,
                    "imports": imports,
                    "source_excerpt": source,
                }
            )

            continue

        if path.suffix.lower() not in SUPPORTED_SOURCE_EXTENSIONS:
            continue

        if path.name.lower().endswith((".min.js", ".bundle.js")):
            continue

        language = item.get("language") or EXTENSION_TO_LANGUAGE.get(path.suffix.lower(), "Unknown")
        analysis_mode = item.get(
            "analysis_mode",
            "ast" if language == "Python" else "heuristic_structural",
        )

        # Prioritize files with meaningful implementation structure.
        interfaces = item.get("interfaces", []) if isinstance(item.get("interfaces"), list) else []
        structs = item.get("structs", []) if isinstance(item.get("structs"), list) else []
        type_aliases = (
            item.get("type_aliases", []) if isinstance(item.get("type_aliases"), list) else []
        )
        exports = item.get("exports", []) if isinstance(item.get("exports"), list) else []
        namespaces = item.get("namespaces", []) if isinstance(item.get("namespaces"), list) else []
        limitations = (
            item.get("limitations", []) if isinstance(item.get("limitations"), list) else []
        )

        import_details = (
            item.get("import_details", []) if isinstance(item.get("import_details"), list) else []
        )
        local_dependencies = (
            item.get("local_dependencies", [])
            if isinstance(item.get("local_dependencies"), list)
            else []
        )
        raw_ref_count = item.get("referenced_by_count", 0)
        referenced_by_count = (
            max(0, raw_ref_count)
            if isinstance(raw_ref_count, int) and not isinstance(raw_ref_count, bool)
            else 0
        )
        normalized_rel_path = relative_path.replace("\\", "/")
        file_api_endpoints = endpoints_by_file.get(normalized_rel_path, [])

        method_count = sum(
            len(c.get("methods", [])) for c in class_details if isinstance(c.get("methods"), list)
        )
        score = (
            len(function_names) * 2
            + method_count * 2
            + len(class_names) * 3
            + len(interfaces) * 2
            + len(structs) * 2
            + len(imports)
            + min(referenced_by_count, 5) * 2
            + len(file_api_endpoints) * 2
            + min(len(local_dependencies), 5)
        )

        candidate_files.append(
            {
                "path": relative_path,
                "repository_path": str(repository),
                "language": language,
                "analysis_mode": analysis_mode,
                "score": score,
                "functions": function_names,
                "classes": class_names,
                "interfaces": interfaces,
                "type_aliases": type_aliases,
                "structs": structs,
                "exports": exports,
                "package": item.get("package"),
                "namespaces": namespaces,
                "limitations": limitations,
                "function_details": function_details,
                "class_details": class_details,
                "imports": imports,
                "import_details": import_details,
                "local_dependencies": local_dependencies,
                "referenced_by_count": referenced_by_count,
                "api_endpoints": file_api_endpoints,
                "errors": item.get("errors", []) if isinstance(item.get("errors"), list) else [],
                "source_excerpt": source,
            }
        )

    candidate_files.sort(key=lambda item: (-item["score"], item["path"]))

    languages = list(summary.get("languages", {}).keys())

    frameworks = report.get("frameworks", [])
    dependencies = report.get("dependencies", [])

    capabilities = []

    framework_capabilities = {
        "FastAPI": "REST API development",
        "Django": "Web application development",
        "Flask": "Lightweight API development",
        "React": "Frontend development",
        "Next.js": "Full-stack web development",
        "Express.js": "Backend API development",
        "Vue.js": "Frontend development",
        "Angular": "Frontend development",
        "Pytest": "Automated testing",
        "Streamlit": "Interactive data applications",
        "Gin": "Go HTTP API development",
        "Echo": "Go HTTP API development",
        "Fiber": "Go HTTP API development",
        "Gorilla Mux": "Go HTTP routing",
        "Spring Boot": "Java backend service development",
        "Spring": "Java application development",
        "Quarkus": "Java cloud-native service development",
        "Micronaut": "Java microservice development",
        "JUnit": "Java automated testing",
    }

    for framework in frameworks:
        capability = framework_capabilities.get(framework)

        if capability and capability not in capabilities:
            capabilities.append(capability)

    for language in languages:
        if language in {
            "Python",
            "JavaScript",
            "TypeScript",
            "Go",
            "Java",
            "C",
            "C++",
        }:
            capabilities.append(f"{language} software development")

    if test_files:
        capabilities.append("Test-driven feature development")

    return {
        "repository": report.get(
            "repository",
            repository.name,
        ),
        "repository_path": str(repository),
        "languages": languages,
        "frameworks": frameworks,
        "dependencies": dependencies,
        "available_capabilities": capabilities,
        "candidate_files": candidate_files[:max_files],
        "test_files": sorted(set(test_files)),
        "test_file_details": sorted(
            test_file_details,
            key=lambda item: item["path"],
        ),
        "unsupported_analysis": report.get("unsupported_analysis", []),
        "architecture": architecture,
        "api_endpoints": api_endpoints,
        "repository_summary": {
            "total_files": summary.get("total_files", 0),
            "functions": summary.get("functions", 0),
            "methods": summary.get("methods", 0),
            "classes": summary.get("classes", 0),
        },
    }
