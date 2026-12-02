"""Static and heuristic API endpoint extraction across supported languages."""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from repoforge.intelligence.file_discovery import (
    MAX_FILE_SIZE,
    is_symlink_or_junction,
    is_within_root,
)

_HTTP_DECORATOR_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head"})
_ROUTE_DECORATOR_NAMES = _HTTP_DECORATOR_METHODS | frozenset({"route", "api_route"})

_EXPRESS_ROUTE_RE = re.compile(
    r"\b(?:app|router)\.(get|post|put|patch|delete|all)\s*\(\s*(?:([\"'`])([^\"'`]*)\2)?"
)
_GO_GIN_ROUTE_RE = re.compile(
    r"\b(?:router|r|e|mux)\.(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|HandleFunc)\s*\(\s*(?:\"([^\"]*)\")?"
)
_GO_HTTP_HANDLE_RE = re.compile(r"\bhttp\.HandleFunc\s*\(\s*(?:\"([^\"]*)\")?")
_SPRING_MAPPING_RE = re.compile(
    r"@(GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping|RequestMapping)\b"
    r"(?:\s*\(([^)]*)\))?"
)
_SPRING_METHOD_MAP = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
}


def has_python_route_decorator(target: Mapping[str, Any]) -> bool:
    """Return True if a Python function/method record has a recognized route decorator."""
    decorators = target.get("decorators", [])
    if not isinstance(decorators, list):
        return False

    route_patterns = (
        ".get(",
        ".post(",
        ".put(",
        ".patch(",
        ".delete(",
        ".route(",
        ".api_route(",
    )
    return any(
        isinstance(decorator, str)
        and any(pattern in decorator.lower() for pattern in route_patterns)
        for decorator in decorators
    )


def _function_for_line(
    functions: list[Any],
    line_number: int,
    *,
    allow_following_lines: int = 0,
) -> str | None:
    """Find the most specific function/method name enclosing or immediately following a line."""
    matches: list[tuple[int, str]] = []
    following_matches: list[tuple[int, str]] = []

    for function in functions:
        if not isinstance(function, Mapping):
            continue
        start = function.get("line")
        end = function.get("end_line")
        name = function.get("name")
        if not isinstance(start, int) or not isinstance(name, str) or not name:
            continue
        if isinstance(end, int) and start <= line_number <= end:
            matches.append((end - start, name))
        elif (
            allow_following_lines > 0 and line_number < start <= line_number + allow_following_lines
        ):
            following_matches.append((start - line_number, name))

    if matches:
        return min(matches)[1]
    if following_matches:
        return min(following_matches)[1]
    return None


def _parse_python_decorator(decorator: str) -> list[tuple[str, str, str]]:
    """
    Parse a Python route decorator string into (method, path, framework_hint) tuples.
    """
    cleaned = decorator.strip().lstrip("@")
    if not cleaned:
        return []

    try:
        expr = ast.parse(cleaned, mode="eval").body
    except SyntaxError:
        expr = None

    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        attr = expr.func.attr.lower()
        if attr not in _ROUTE_DECORATOR_NAMES:
            return []

        path = ""
        if (
            expr.args
            and isinstance(expr.args[0], ast.Constant)
            and isinstance(expr.args[0].value, str)
        ):
            path = expr.args[0].value
        else:
            for kw in expr.keywords:
                if (
                    kw.arg in {"path", "rule"}
                    and isinstance(kw.value, ast.Constant)
                    and isinstance(kw.value.value, str)
                ):
                    path = kw.value.value
                    break

        receiver_name = ""
        if isinstance(expr.func.value, ast.Name):
            receiver_name = expr.func.value.id.lower()

        if attr in _HTTP_DECORATOR_METHODS:
            framework_hint = "Flask" if receiver_name in {"bp", "blueprint"} else "FastAPI"
            return [(attr.upper(), path, framework_hint)]

        framework_hint = "Flask" if attr == "route" else "FastAPI"
        methods: list[str] = []
        for kw in expr.keywords:
            if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                for elt in kw.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        upper = elt.value.strip().upper()
                        if upper:
                            methods.append(upper)
        if not methods:
            methods = ["GET"]
        return [(method, path, framework_hint) for method in methods]

    fallback = re.search(
        r"\.(get|post|put|patch|delete|options|head|route|api_route)\s*\(([^)]*)\)",
        cleaned,
        re.IGNORECASE,
    )
    if not fallback:
        return []

    attr = fallback.group(1).lower()
    args_text = fallback.group(2)
    path_match = re.search(r"[\"']([^\"']*)[\"']", args_text)
    path = path_match.group(1) if path_match else ""
    if attr in _HTTP_DECORATOR_METHODS:
        return [(attr.upper(), path, "FastAPI")]
    return [("GET", path, "Flask" if attr == "route" else "FastAPI")]


def detect_non_python_route_lines(
    source: str,
    language: str,
    functions: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Detect non-Python HTTP route/handler registrations using conservative regexes.

    Shared by api_analyzer and evidence_detector to avoid duplicate route logic.
    """
    if not source:
        return []

    fn_list = functions if isinstance(functions, list) else []
    results: list[dict[str, Any]] = []

    for line_num, raw_line in enumerate(source.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(("//", "/*", "*")):
            continue

        if language in {"JavaScript", "TypeScript"}:
            for match in _EXPRESS_ROUTE_RE.finditer(stripped):
                method_raw = match.group(1).upper()
                method = "ANY" if method_raw == "ALL" else method_raw
                path = match.group(3) or ""
                results.append(
                    {
                        "path": path,
                        "method": method,
                        "handler_symbol": _function_for_line(fn_list, line_num),
                        "line": line_num,
                        "framework_hint": "Express.js",
                        "analysis_basis": "heuristic_regex",
                        "line_text": stripped,
                    }
                )

        elif language == "Go":
            for match in _GO_GIN_ROUTE_RE.finditer(stripped):
                method_raw = match.group(1)
                is_handle_func = method_raw == "HandleFunc"
                method = "ANY" if is_handle_func else method_raw.upper()
                path = match.group(2) or ""
                results.append(
                    {
                        "path": path,
                        "method": method,
                        "handler_symbol": _function_for_line(fn_list, line_num),
                        "line": line_num,
                        "framework_hint": "net/http" if is_handle_func else "Gin",
                        "analysis_basis": "heuristic_regex",
                        "line_text": stripped,
                    }
                )
            for match in _GO_HTTP_HANDLE_RE.finditer(stripped):
                path = match.group(1) or ""
                results.append(
                    {
                        "path": path,
                        "method": "ANY",
                        "handler_symbol": _function_for_line(fn_list, line_num),
                        "line": line_num,
                        "framework_hint": "net/http",
                        "analysis_basis": "heuristic_regex",
                        "line_text": stripped,
                    }
                )

        elif language == "Java":
            for match in _SPRING_MAPPING_RE.finditer(stripped):
                annotation = match.group(1)
                args_text = match.group(2) or ""
                if annotation in _SPRING_METHOD_MAP:
                    method = _SPRING_METHOD_MAP[annotation]
                else:
                    req_match = re.search(
                        r"RequestMethod\.(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)",
                        args_text,
                    )
                    method = req_match.group(1) if req_match else "ANY"

                path_match = re.search(
                    r"(?:(?:value|path)\s*=\s*)?\"([^\"]*)\"",
                    args_text,
                )
                path = path_match.group(1) if path_match else ""
                results.append(
                    {
                        "path": path,
                        "method": method,
                        "handler_symbol": _function_for_line(
                            fn_list,
                            line_num,
                            allow_following_lines=3,
                        ),
                        "line": line_num,
                        "framework_hint": "Spring",
                        "analysis_basis": "heuristic_regex",
                        "line_text": stripped,
                    }
                )

    return results


def _safe_read_source(
    repo_path: Path | None,
    file_path: str,
) -> tuple[str | None, str | None]:
    """Safely read a repository file within repo_path without following symlinks."""
    if repo_path is None or not file_path:
        return None, None

    stripped = file_path.strip()
    normalized = stripped.replace("\\", "/")
    posix_rel = PurePosixPath(normalized)
    windows_rel = PureWindowsPath(stripped)
    if (
        posix_rel.is_absolute()
        or windows_rel.is_absolute()
        or bool(windows_rel.drive)
        or not posix_rel.parts
        or ".." in posix_rel.parts
    ):
        return None, f"Skipped unsafe file path during API analysis: {file_path}"

    try:
        resolved_root = repo_path.resolve()
        cursor = resolved_root
        for part in posix_rel.parts:
            cursor = cursor / part
            if is_symlink_or_junction(cursor) or not is_within_root(cursor, resolved_root):
                return None, None
        candidate = cursor
        if not candidate.is_file():
            return None, None
        if candidate.stat().st_size > MAX_FILE_SIZE:
            return None, f"Skipped oversized file during API analysis: {file_path}"
        return candidate.read_text(encoding="utf-8", errors="replace"), None
    except (OSError, ValueError, RuntimeError):
        return None, f"Could not read file during API analysis: {file_path}"


def _infer_language(record: Mapping[str, Any], file_path: str) -> str:
    language = record.get("language")
    if isinstance(language, str) and language.strip():
        return language.strip()

    suffix = Path(file_path).suffix.lower()
    return {
        ".py": "Python",
        ".js": "JavaScript",
        ".jsx": "JavaScript",
        ".ts": "TypeScript",
        ".tsx": "TypeScript",
        ".go": "Go",
        ".java": "Java",
    }.get(suffix, "Unknown")


def analyze_api_endpoints(
    code_analysis: list[dict[str, Any]],
    repo_path: Path | None = None,
) -> dict[str, Any]:
    """Extract structured API endpoint records from static code analysis and safe source reads."""
    if not isinstance(code_analysis, list):
        return {
            "endpoints": [],
            "total_endpoints": 0,
            "limitations": ["Invalid code_analysis input; expected a list of file records."],
        }

    endpoints: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, str, str, str | None]] = set()
    limitations: list[str] = []
    used_heuristic = False

    def _add_endpoint(
        *,
        path: str,
        method: str,
        handler_symbol: str | None,
        file_path: str,
        line: int | None,
        framework_hint: str,
        analysis_basis: str,
    ) -> None:
        key = (file_path, line, method, path, handler_symbol)
        if key in seen:
            return
        seen.add(key)
        endpoints.append(
            {
                "path": path,
                "method": method,
                "handler_symbol": handler_symbol,
                "file_path": file_path,
                "line": line,
                "framework_hint": framework_hint,
                "analysis_basis": analysis_basis,
            }
        )

    for record in code_analysis:
        if not isinstance(record, Mapping):
            continue

        raw_path = record.get("path") or record.get("file")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        file_path = raw_path.strip().replace("\\", "/")
        language = _infer_language(record, file_path)

        if language == "Python":
            callables: list[Mapping[str, Any]] = []
            functions = record.get("functions", [])
            if isinstance(functions, list):
                callables.extend(fn for fn in functions if isinstance(fn, Mapping))
            classes = record.get("classes", [])
            if isinstance(classes, list):
                for cls in classes:
                    if isinstance(cls, Mapping) and isinstance(cls.get("method_details"), list):
                        callables.extend(m for m in cls["method_details"] if isinstance(m, Mapping))

            for func in callables:
                decorators = func.get("decorators", [])
                if not isinstance(decorators, list):
                    continue
                handler_name = func.get("name") if isinstance(func.get("name"), str) else None
                line_num = func.get("line") if isinstance(func.get("line"), int) else None
                for decorator in decorators:
                    if not isinstance(decorator, str):
                        continue
                    for method, route_path, framework_hint in _parse_python_decorator(decorator):
                        _add_endpoint(
                            path=route_path,
                            method=method,
                            handler_symbol=handler_name,
                            file_path=file_path,
                            line=line_num,
                            framework_hint=framework_hint,
                            analysis_basis="ast_decorator",
                        )

        elif language in {"JavaScript", "TypeScript", "Go", "Java"}:
            source, warning = _safe_read_source(repo_path, file_path)
            if warning:
                limitations.append(warning)
            if source is None:
                excerpt = record.get("source_excerpt")
                source = excerpt if isinstance(excerpt, str) else None
            if not source:
                continue

            used_heuristic = True
            functions = record.get("functions", [])
            fn_list = functions if isinstance(functions, list) else []
            for hit in detect_non_python_route_lines(source, language, fn_list):
                _add_endpoint(
                    path=str(hit["path"]),
                    method=str(hit["method"]),
                    handler_symbol=hit["handler_symbol"],
                    file_path=file_path,
                    line=hit["line"],
                    framework_hint=str(hit["framework_hint"]),
                    analysis_basis=str(hit["analysis_basis"]),
                )

    if used_heuristic:
        limitations.append(
            "Non-Python API endpoint detection uses heuristic regex matching and may miss "
            "dynamic or multi-line route registrations."
        )

    return {
        "endpoints": endpoints,
        "total_endpoints": len(endpoints),
        "limitations": limitations,
    }
