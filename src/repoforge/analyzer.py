import posixpath
import re
from pathlib import Path, PurePosixPath
from typing import Any

from repoforge.intelligence.api_analyzer import analyze_api_endpoints
from repoforge.intelligence.architecture import (
    analyze_architecture,
)
from repoforge.intelligence.ast_analyzer import (
    analyze_python_repository,
)
from repoforge.intelligence.file_discovery import MAX_FILE_SIZE, is_within_root
from repoforge.intelligence.framework_detector import (
    detect_frameworks,
)
from repoforge.intelligence.language_analyzer import (
    analyze_multilanguage_repository,
)
from repoforge.scanner import scan_repository

_JS_TS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx")


def _count_methods(files: list[dict[str, Any]]) -> int:
    total = 0
    for item in files:
        for cls in item.get("classes", []):
            if isinstance(cls, dict):
                methods = cls.get("methods", [])
                if isinstance(methods, list):
                    total += len(methods)
    return total


def _read_go_module_prefix(root: Path) -> str | None:
    go_mod = root / "go.mod"
    if not is_within_root(go_mod, root) or not go_mod.is_file():
        return None
    try:
        if go_mod.stat().st_size > MAX_FILE_SIZE:
            return None
        for line in go_mod.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"^\s*module\s+(\S+)", line)
            if match:
                return match.group(1).strip()
    except OSError:
        return None
    return None


def _resolve_js_ts_import(
    source_path: str,
    specifier: str,
    known_paths: set[str],
) -> str | None:
    if not specifier.startswith(("./", "../")):
        return None

    parent = PurePosixPath(source_path).parent.as_posix()
    joined = specifier if parent in {"", "."} else f"{parent}/{specifier}"
    normalized = posixpath.normpath(joined)
    if normalized.startswith("../") or normalized == "..":
        return None

    candidates = [normalized]
    for ext in _JS_TS_EXTENSIONS:
        candidates.append(f"{normalized}{ext}")
    for ext in _JS_TS_EXTENSIONS:
        candidates.append(f"{normalized}/index{ext}")

    for candidate in candidates:
        if candidate in known_paths and candidate != source_path:
            return candidate
    return None


def _populate_import_relationships(
    code_files: list[dict[str, Any]],
    root: Path,
) -> None:
    known_paths = {
        item["path"]: item
        for item in code_files
        if isinstance(item, dict) and isinstance(item.get("path"), str)
    }
    known_set = set(known_paths.keys())
    go_module_prefix = _read_go_module_prefix(root)

    go_dirs: dict[str, list[str]] = {}
    for file_path, item in known_paths.items():
        if item.get("language") == "Go":
            parent_dir = PurePosixPath(file_path).parent.as_posix()
            norm_dir = "" if parent_dir == "." else parent_dir
            go_dirs.setdefault(norm_dir, []).append(file_path)

    for file_path, item in known_paths.items():
        language = item.get("language")
        local_deps: set[str] = set()

        if language == "Python":
            import_details = item.get("import_details", [])
            if isinstance(import_details, list):
                for detail in import_details:
                    if isinstance(detail, dict):
                        resolved = detail.get("resolved_path")
                        if (
                            isinstance(resolved, str)
                            and resolved in known_set
                            and resolved != file_path
                        ):
                            local_deps.add(resolved)

            if not local_deps:
                for imp in item.get("imports", []):
                    if not isinstance(imp, str) or not imp:
                        continue
                    imp_slash = imp.replace(".", "/")
                    for candidate in (
                        f"{imp_slash}.py",
                        f"{imp_slash}/__init__.py",
                        f"src/{imp_slash}.py",
                        f"src/{imp_slash}/__init__.py",
                    ):
                        if candidate in known_set and candidate != file_path:
                            local_deps.add(candidate)
                            break

        elif language in {"JavaScript", "TypeScript"}:
            for imp in item.get("imports", []):
                if not isinstance(imp, str) or not imp:
                    continue
                resolved = _resolve_js_ts_import(file_path, imp, known_set)
                if resolved:
                    local_deps.add(resolved)

        elif language == "Go":
            for imp in item.get("imports", []):
                if not isinstance(imp, str) or not imp:
                    continue
                target_dir: str | None = None
                if go_module_prefix and (
                    imp == go_module_prefix or imp.startswith(f"{go_module_prefix}/")
                ):
                    target_dir = "" if imp == go_module_prefix else imp[len(go_module_prefix) + 1 :]
                elif imp in go_dirs:
                    target_dir = imp

                if target_dir is not None:
                    for target_file in go_dirs.get(target_dir, []):
                        if target_file != file_path:
                            local_deps.add(target_file)

        item["local_dependencies"] = sorted(local_deps)

    ref_counts: dict[str, int] = dict.fromkeys(known_paths, 0)
    for item in known_paths.values():
        for dep in item.get("local_dependencies", []):
            if dep in ref_counts:
                ref_counts[dep] += 1

    for file_path, item in known_paths.items():
        item["referenced_by_count"] = ref_counts.get(file_path, 0)


def analyze_repository(repo_path: str | Path) -> dict[str, Any]:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    scan = scan_repository(str(root))

    ast_report = analyze_python_repository(str(root))
    for item in ast_report["files"]:
        item.setdefault("language", "Python")
        item.setdefault("analysis_mode", "ast")

    multi_report = analyze_multilanguage_repository(str(root))

    all_code_files = ast_report["files"] + multi_report["files"]
    _populate_import_relationships(all_code_files, root)

    unsupported_analysis = []
    for item in all_code_files:
        for err in item.get("errors", []):
            unsupported_analysis.append(
                {
                    "path": item.get("path", item.get("file")),
                    "language": item.get("language", "Unknown"),
                    "reason": err,
                }
            )

    framework_report = detect_frameworks(str(root))

    architecture_report = analyze_architecture(str(root))

    api_report = analyze_api_endpoints(all_code_files, repo_path=root)

    return {
        "repository": scan["repository"],
        "summary": {
            "total_files": scan["total_files"],
            "languages": scan["languages"],
            "python_files": ast_report["total_python_files"],
            "analyzed_files": len(all_code_files),
            "functions": (ast_report["total_functions"] + multi_report["total_functions"]),
            "methods": (ast_report.get("total_methods", 0) + _count_methods(multi_report["files"])),
            "classes": (ast_report["total_classes"] + multi_report["total_classes"]),
        },
        "frameworks": framework_report["frameworks"],
        "dependencies": framework_report["dependencies"],
        "testing": {
            "test_files": scan["test_files"],
        },
        "architecture": architecture_report,
        "api_endpoints": api_report["endpoints"],
        "api_analysis": api_report,
        "code_analysis": all_code_files,
        "unsupported_analysis": unsupported_analysis,
        "manifest_warnings": framework_report.get("manifest_warnings", []),
        "config_files": scan["config_files"],
    }
