import ast
import re
import tokenize
from collections.abc import Iterator, Mapping
from io import StringIO
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from repoforge.intelligence.api_analyzer import (
    detect_non_python_route_lines,
    has_python_route_decorator,
)
from repoforge.intelligence.file_discovery import MAX_FILE_SIZE, is_within_root

CATEGORY_THRESHOLDS = {
    "feature": 0.40,
    "bug_fix": 0.40,
    "refactoring": 0.50,
    "api": 0.60,
    "security": 0.50,
    "performance": 0.50,
}


_INPUT_NAMES = {
    "input",
    "request",
    "data",
    "params",
    "query",
    "body",
    "headers",
    "filename",
    "filepath",
    "file_path",
}


_SENSITIVE_CALLS = {
    "eval",
    "exec",
    "pickle.loads",
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
}


_FILE_FUNCTIONS = {
    "open",
    "os.open",
    "os.remove",
    "os.unlink",
    "os.rmdir",
    "shutil.rmtree",
}


_PATH_METHODS = {
    "open",
    "read_text",
    "read_bytes",
    "write_text",
    "write_bytes",
    "unlink",
    "rmdir",
    "mkdir",
    "rename",
    "replace",
}


_DATABASE_RECEIVERS = {
    "cursor",
    "connection",
    "conn",
    "session",
    "db",
    "database",
}


def _source_lines(source: str) -> list[str]:
    return source.splitlines()


def _has_route_decorator(target: Mapping[str, Any]) -> bool:
    return has_python_route_decorator(target)


def _attribute_name(node: ast.AST) -> str | None:
    parts = []

    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value

    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))

    if isinstance(node, ast.Call):
        called_name = _attribute_name(node.func)
        if called_name:
            parts.append(f"{called_name}()")
            return ".".join(reversed(parts))

    return None


def _line_entries(source: str, line_numbers: set[int]) -> list[tuple[int, str]]:
    lines = _source_lines(source)
    return [
        (line_number, lines[line_number - 1].strip())
        for line_number in sorted(line_numbers)
        if 1 <= line_number <= len(lines)
    ]


def _line_evidence(source: str, line_numbers: set[int]) -> list[str]:
    return [text for _, text in _line_entries(source, line_numbers)]


def _names_in(node: ast.AST) -> set[str]:
    return {child.id.lower() for child in ast.walk(node) if isinstance(child, ast.Name)}


def _is_database_execute(call: ast.Call) -> bool:
    call_name = _attribute_name(call.func)

    if not call_name or not call_name.endswith(".execute"):
        return False

    receiver = call_name.rsplit(".", 1)[0].lower()
    receiver_parts = set(receiver.split("."))

    return bool(receiver_parts & _DATABASE_RECEIVERS)


def _is_path_receiver(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        called_name = _attribute_name(node.func)
        return called_name in {"Path", "pathlib.Path"}

    if isinstance(node, ast.Name):
        return node.id.lower() in {
            "path",
            "file_path",
            "filepath",
            "target_path",
            "destination_path",
            "source_path",
        }

    if isinstance(node, ast.Attribute):
        name = _attribute_name(node)
        return bool(name and name.lower().endswith("_path"))

    return False


def _is_file_call(call: ast.Call) -> bool:
    call_name = _attribute_name(call.func)

    if call_name in _FILE_FUNCTIONS:
        return True

    if isinstance(call.func, ast.Attribute):
        return call.func.attr in _PATH_METHODS and _is_path_receiver(call.func.value)

    return False


def _is_untrusted_path_use(
    call: ast.Call,
    tainted_names: set[str],
) -> bool:
    if not tainted_names:
        return False

    if isinstance(call.func, ast.Attribute):
        receiver = call.func.value
        if _is_path_receiver(receiver) and _names_in(receiver) & tainted_names:
            return True

    relevant_arguments = list(call.args)
    relevant_arguments.extend(
        keyword.value
        for keyword in call.keywords
        if keyword.arg not in {"mode", "encoding", "errors"}
    )

    return any(_names_in(argument) & tainted_names for argument in relevant_arguments)


def _resolve_analysis_source(candidate: Mapping[str, Any]) -> tuple[str, str | None]:
    """
    Resolve the complete source text for AST analysis without relying on
    truncated excerpts when a valid repository file path is available.
    """
    errors = candidate.get("errors", [])
    if isinstance(errors, list) and any(
        isinstance(err, str) and "size limit" in err.lower() for err in errors
    ):
        return "", "File exceeds analysis size limit"

    repo_path_raw = candidate.get("repository_path")
    relative_raw = candidate.get("path")

    if (
        isinstance(repo_path_raw, str)
        and repo_path_raw
        and isinstance(relative_raw, str)
        and relative_raw
    ):
        stripped_rel = relative_raw.strip()
        normalized = stripped_rel.replace("\\", "/")
        posix_rel = PurePosixPath(normalized)
        win_rel = PureWindowsPath(stripped_rel)
        if (
            not posix_rel.is_absolute()
            and not win_rel.is_absolute()
            and not win_rel.drive
            and ".." not in posix_rel.parts
        ):
            try:
                root = Path(repo_path_raw).resolve()
                file_path = root / Path(*posix_rel.parts)
                if is_within_root(file_path, root) and file_path.is_file():
                    if file_path.stat().st_size > MAX_FILE_SIZE:
                        return "", "File exceeds analysis size limit"
                    return file_path.read_text(encoding="utf-8", errors="replace"), None
            except (OSError, ValueError, RuntimeError):
                pass

    excerpt = candidate.get("source_excerpt", "")
    return (excerpt[:MAX_FILE_SIZE] if isinstance(excerpt, str) else ""), None


def _iter_function_scope_nodes(
    node: ast.AST,
    include_root: bool = False,
):
    """Yield AST nodes within a single function scope without entering nested scopes."""
    if include_root:
        yield node

    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield child
        yield from _iter_function_scope_nodes(child, include_root=False)


def _collect_function_tainted_names(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    """
    Collect tainted variable names within a single function scope.

    Heuristic limitations:
    - Uses parameter name conventions (_INPUT_NAMES) as untrusted sources.
    - Tracks intra-function assignments without inter-procedural, aliasing,
      attribute-level, or full path-sensitive dataflow analysis.
    """
    tainted: set[str] = set()

    for argument in (
        list(func_node.args.posonlyargs)
        + list(func_node.args.args)
        + list(func_node.args.kwonlyargs)
    ):
        if argument.arg.lower() in _INPUT_NAMES:
            tainted.add(argument.arg)

    if func_node.args.vararg and func_node.args.vararg.arg.lower() in _INPUT_NAMES:
        tainted.add(func_node.args.vararg.arg)

    if func_node.args.kwarg and func_node.args.kwarg.arg.lower() in _INPUT_NAMES:
        tainted.add(func_node.args.kwarg.arg)

    if not tainted:
        return tainted

    for node in _iter_function_scope_nodes(func_node):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = getattr(node, "value", None)
            if value is None:
                continue

            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value_uses_tainted = bool(_names_in(value) & {name.lower() for name in tainted})

            for target in targets:
                if value_uses_tainted:
                    for name in ast.walk(target):
                        if isinstance(name, ast.Name):
                            tainted.add(name.id)
                elif isinstance(target, ast.Name):
                    tainted.discard(target.id)

        elif isinstance(node, (ast.With, ast.AsyncWith)):
            tainted_lower = {name.lower() for name in tainted}
            for item in node.items:
                if item.optional_vars is None:
                    continue
                if _names_in(item.context_expr) & tainted_lower:
                    for name in ast.walk(item.optional_vars):
                        if isinstance(name, ast.Name):
                            tainted.add(name.id)

    return tainted


def _get_source_evidence(source: str) -> dict[str, Any]:
    evidence: dict[str, Any] = {
        "incomplete_markers": [],
        "input_boundaries": [],
        "sensitive_operations": [],
        "database_operations": [],
        "unsafe_file_operations": [],
        "ast_functions": [],
        "syntax_error": None,
    }

    if not source.strip():
        return evidence

    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError) as exc:
        tree = None
        evidence["syntax_error"] = str(exc)

    incomplete_lines: set[int] = set()
    input_lines: set[int] = set()
    sensitive_lines: set[int] = set()
    database_lines: set[int] = set()
    unsafe_file_lines: set[int] = set()

    try:
        tokens = tokenize.generate_tokens(StringIO(source).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT and re.search(
                r"\b(TODO|FIXME|XXX)\b",
                token.string,
                re.IGNORECASE,
            ):
                incomplete_lines.add(token.start[0])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass

    if tree is not None:
        ast_functions: list[dict[str, Any]] = []
        function_taint: dict[int, set[str]] = {}

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                ast_functions.append(
                    {
                        "name": node.name,
                        "line": node.lineno,
                        "end_line": node.end_lineno,
                    }
                )
                tainted = _collect_function_tainted_names(node)
                tainted_lower = {name.lower() for name in tainted}
                for child in _iter_function_scope_nodes(node):
                    if isinstance(child, ast.Call):
                        function_taint[id(child)] = tainted_lower

            if isinstance(node, ast.Name) and node.id.lower() in _INPUT_NAMES:
                input_lines.add(node.lineno)

            if isinstance(node, ast.arg) and node.arg.lower() in _INPUT_NAMES:
                input_lines.add(node.lineno)

            if isinstance(node, ast.Raise):
                exception = node.exc
                if isinstance(exception, ast.Call):
                    exception = exception.func
                if isinstance(exception, ast.Name) and exception.id == "NotImplementedError":
                    incomplete_lines.add(node.lineno)

            if not isinstance(node, ast.Call):
                continue

            call_name = _attribute_name(node.func)

            if call_name in _SENSITIVE_CALLS:
                sensitive_lines.add(node.lineno)

            if _is_database_execute(node):
                database_lines.add(node.lineno)

            scoped_tainted = function_taint.get(id(node), set())
            if _is_file_call(node) and _is_untrusted_path_use(
                node,
                scoped_tainted,
            ):
                unsafe_file_lines.add(node.lineno)

        evidence["ast_functions"] = ast_functions

    evidence["incomplete_markers"] = _line_entries(source, incomplete_lines)
    evidence["input_boundaries"] = _line_entries(source, input_lines)
    evidence["sensitive_operations"] = _line_entries(source, sensitive_lines)
    evidence["database_operations"] = _line_entries(source, database_lines)
    evidence["unsafe_file_operations"] = _line_entries(source, unsafe_file_lines)

    return evidence


def _analyze_function_size(
    target: Mapping[str, Any],
) -> dict[str, Any]:
    start = target.get("line")
    end = target.get("end_line")
    parameters = target.get("parameters", [])

    if not isinstance(parameters, list):
        parameters = []

    if (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not isinstance(end, int)
        or isinstance(end, bool)
    ):
        line_count = None
    else:
        line_count = max(0, end - start + 1)

    return {
        "line_count": line_count,
        "parameter_count": len(parameters),
    }


def _nested_loop_findings(
    source: str,
) -> list[dict[str, Any]]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError):
        return []

    findings = []

    class LoopVisitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.function_stack: list[str] = []
            self.loop_stack: list[ast.AST] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.function_stack.append(node.name)
            self.generic_visit(node)
            self.function_stack.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self.function_stack.append(node.name)
            self.generic_visit(node)
            self.function_stack.pop()

        def _visit_loop(self, node: ast.AST) -> None:
            if self.loop_stack:
                findings.append(
                    {
                        "target_symbol": (self.function_stack[-1] if self.function_stack else None),
                        "line": getattr(node, "lineno", None),
                        "depth": len(self.loop_stack) + 1,
                    }
                )

            self.loop_stack.append(node)
            for child in ast.iter_child_nodes(node):
                self.visit(child)
            self.loop_stack.pop()

        def visit_For(self, node: ast.For) -> None:
            self._visit_loop(node)

        def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
            self._visit_loop(node)

        def visit_While(self, node: ast.While) -> None:
            self._visit_loop(node)

    visitor = LoopVisitor()
    visitor.visit(tree)
    return findings


def _function_for_line(
    functions: list[Any],
    line_number: int,
) -> str | None:
    matches = []

    for function in functions:
        if not isinstance(function, Mapping):
            continue

        start = function.get("line")
        end = function.get("end_line")
        name = function.get("name")

        if (
            isinstance(start, int)
            and isinstance(end, int)
            and isinstance(name, str)
            and start <= line_number <= end
        ):
            matches.append((end - start, name))

    if not matches:
        return None

    return min(matches)[1]


def _infer_candidate_language(candidate: Mapping[str, Any]) -> str:
    language = candidate.get("language")
    if isinstance(language, str) and language.strip():
        return language.strip()

    path = candidate.get("path")
    if isinstance(path, str) and path.strip():
        suffix = Path(path.strip()).suffix.lower()
        extension_map = {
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
        if suffix in extension_map:
            return extension_map[suffix]

    return "Python"


def _iter_c_style_comments(source: str) -> Iterator[tuple[int, str]]:
    """Yield ``(start_offset, comment_text)`` for C-style comments in O(N)."""
    line_pos = source.find("//")
    block_pos = source.find("/*")
    i = 0
    n = len(source)

    while i < n:
        if line_pos != -1 and line_pos < i:
            line_pos = source.find("//", i)
        if block_pos != -1 and block_pos < i:
            block_pos = source.find("/*", i)
        if line_pos == -1 and block_pos == -1:
            break

        if block_pos == -1 or (line_pos != -1 and line_pos < block_pos):
            end = source.find("\n", line_pos + 2)
            if end == -1:
                end = n
            yield (line_pos, source[line_pos:end])
            i = end
        else:
            close = source.find("*/", block_pos + 2)
            if close == -1:
                # Unclosed block comment: stop without rescanning to preserve O(N) time.
                break
            end = close + 2
            yield (block_pos, source[block_pos:end])
            i = end


def _detect_non_python_evidence(
    candidate: Mapping[str, Any],
    language: str,
    source: str,
    source_path: str,
    functions: list[Any],
) -> list[dict[str, Any]]:
    """
    Detect conservative, heuristic structural evidence for non-Python files.

    Does not claim AST-level security or performance analysis.
    """
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str | None, str]] = set()

    def add_finding(
        category: str,
        evidence_type: str,
        target_symbol: str | None,
        rationale: str,
        confidence: float,
        evidence_items: list[str],
    ) -> None:
        if confidence < CATEGORY_THRESHOLDS[category]:
            return
        identity = (category, evidence_type, target_symbol, source_path)
        if identity in seen:
            return
        seen.add(identity)
        findings.append(
            {
                "category": category,
                "evidence_type": evidence_type,
                "analysis_basis": "heuristic_structural",
                "language": language,
                "target_symbol": target_symbol,
                "source_path": source_path,
                "rationale": rationale,
                "confidence": confidence,
                "evidence_items": evidence_items,
            }
        )

    # 1. Structural complexity from extracted function metrics
    for function in functions:
        if not isinstance(function, Mapping):
            continue
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue

        metrics = _analyze_function_size(function)
        evidence_items = []
        if isinstance(metrics["line_count"], int) and metrics["line_count"] >= 50:
            evidence_items.append(f"Function spans {metrics['line_count']} lines")
        if metrics["parameter_count"] >= 7:
            evidence_items.append(f"Function has {metrics['parameter_count']} parameters")

        if evidence_items:
            add_finding(
                "refactoring",
                "function_complexity_indicator",
                name,
                (
                    f"Heuristic structural analysis in {language} "
                    "indicates a large or wide-parameter function."
                ),
                0.65,
                evidence_items,
            )

    # 2. Explicit TODO/FIXME/XXX markers in C-style comments (linear-time scanner)
    todo_entries: list[tuple[int, str]] = []
    for start_offset, comment_text in _iter_c_style_comments(source):
        if re.search(r"\b(TODO|FIXME|XXX)\b", comment_text, re.IGNORECASE):
            line_num = source[:start_offset].count("\n") + 1
            first_line = comment_text.splitlines()[0].strip()
            todo_entries.append((line_num, first_line))

    grouped_todos: dict[str | None, list[str]] = {}
    for line_num, text in todo_entries:
        symbol = _function_for_line(functions, line_num)
        grouped_todos.setdefault(symbol, []).append(text)

    for symbol, lines in grouped_todos.items():
        add_finding(
            "bug_fix",
            "incomplete_implementation_marker",
            symbol,
            f"The {language} source contains an explicit incomplete-work comment marker.",
            0.65,
            lines[:5],
        )

    # 3. Concrete HTTP route/handler patterns (prefer precomputed api_endpoints)
    raw_endpoints = candidate.get("api_endpoints")
    api_endpoints = (
        [ep for ep in raw_endpoints if isinstance(ep, Mapping)]
        if isinstance(raw_endpoints, list)
        else []
    )
    if api_endpoints:
        for ep in api_endpoints:
            raw_handler = ep.get("handler_symbol")
            handler_symbol = raw_handler if isinstance(raw_handler, str) and raw_handler else None
            method = str(ep.get("method") or "ANY")
            route_path = str(ep.get("path") or "")
            summary = f"{method} {route_path}".strip()
            add_finding(
                "api",
                "route_handler_heuristic",
                handler_symbol,
                f"Heuristic pattern matched an HTTP route/handler registration in {language}.",
                0.70,
                [summary] if summary else ["HTTP route registration"],
            )
            if handler_symbol:
                add_finding(
                    "feature",
                    "api_extension_point",
                    handler_symbol,
                    (
                        f"The {language} route handler `{handler_symbol}` "
                        "exposes an API extension surface."
                    ),
                    0.65,
                    [summary] if summary else [f"Route handler: {handler_symbol}"],
                )
    else:
        for hit in detect_non_python_route_lines(source, language, functions):
            handler_symbol = hit["handler_symbol"]
            add_finding(
                "api",
                "route_handler_heuristic",
                handler_symbol,
                f"Heuristic pattern matched an HTTP route/handler registration in {language}.",
                0.70,
                [hit["line_text"]],
            )
            if isinstance(handler_symbol, str) and handler_symbol:
                add_finding(
                    "feature",
                    "api_extension_point",
                    handler_symbol,
                    (
                        f"The {language} route handler `{handler_symbol}` "
                        "exposes an API extension surface."
                    ),
                    0.65,
                    [hit["line_text"]],
                )

    return findings


def detect_category_evidence(
    candidate: Mapping[str, Any],
) -> list[dict[str, Any]]:
    if not isinstance(candidate, Mapping):
        return []

    source, size_error = _resolve_analysis_source(candidate)

    source_path = candidate.get("path", "unknown")
    if not isinstance(source_path, str):
        source_path = "unknown"

    functions = candidate.get("function_details", [])
    if not isinstance(functions, list):
        functions = []

    language = _infer_candidate_language(candidate)
    if language != "Python":
        if size_error or not source.strip():
            return []
        return _detect_non_python_evidence(
            candidate=candidate,
            language=language,
            source=source,
            source_path=source_path,
            functions=functions,
        )

    source_evidence = (
        _get_source_evidence(source)
        if not size_error
        else {
            "incomplete_markers": [],
            "input_boundaries": [],
            "sensitive_operations": [],
            "database_operations": [],
            "unsafe_file_operations": [],
            "ast_functions": [],
            "syntax_error": None,
        }
    )
    class_details = candidate.get("class_details", [])
    if not isinstance(class_details, list):
        class_details = []

    method_details: list[Mapping[str, Any]] = []
    for cls in class_details:
        if isinstance(cls, Mapping) and isinstance(cls.get("method_details"), list):
            method_details.extend(
                method for method in cls["method_details"] if isinstance(method, Mapping)
            )

    all_callable_details: list[Any] = list(functions) + method_details
    target_functions = source_evidence["ast_functions"] or all_callable_details
    findings = []
    seen = set()

    def add_finding(
        category: str,
        evidence_type: str,
        target_symbol: str | None,
        rationale: str,
        confidence: float,
        evidence_items: list[str],
    ) -> None:
        if confidence < CATEGORY_THRESHOLDS[category]:
            return

        identity = (
            category,
            evidence_type,
            target_symbol,
            source_path,
        )

        if identity in seen:
            return

        seen.add(identity)

        findings.append(
            {
                "category": category,
                "evidence_type": evidence_type,
                "target_symbol": target_symbol,
                "source_path": source_path,
                "rationale": rationale,
                "confidence": confidence,
                "evidence_items": evidence_items,
            }
        )

    def group_by_function(
        entries: list[tuple[int, str]],
    ) -> dict[str | None, list[str]]:
        grouped: dict[str | None, list[str]] = {}
        for line_number, text in entries:
            symbol = _function_for_line(target_functions, line_number)
            grouped.setdefault(symbol, []).append(text)
        return grouped

    for symbol, lines in group_by_function(source_evidence["incomplete_markers"]).items():
        add_finding(
            "bug_fix",
            "incomplete_implementation_marker",
            symbol,
            "The source contains an explicit incomplete-work marker that warrants investigation.",
            0.75,
            lines[:5],
        )

    for function in all_callable_details:
        if not isinstance(function, Mapping):
            continue

        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue

        metrics = _analyze_function_size(function)
        evidence_items = []

        line_count = metrics["line_count"]
        parameter_count = metrics["parameter_count"]

        if isinstance(line_count, int) and line_count >= 50:
            evidence_items.append(f"Function spans {line_count} lines")

        if parameter_count >= 7:
            evidence_items.append(f"Function has {parameter_count} parameters")

        if evidence_items:
            add_finding(
                "refactoring",
                "function_complexity_indicator",
                name,
                "The function has structural characteristics "
                "that may justify a maintainability review.",
                0.70,
                evidence_items,
            )

    raw_endpoints = candidate.get("api_endpoints")
    api_endpoints = (
        [ep for ep in raw_endpoints if isinstance(ep, Mapping)]
        if isinstance(raw_endpoints, list)
        else []
    )
    decorators_by_symbol: dict[str, list[str]] = {}
    for function in all_callable_details:
        if not isinstance(function, Mapping):
            continue
        fn_name = function.get("name")
        fn_decorators = function.get("decorators", [])
        if isinstance(fn_name, str) and fn_name and isinstance(fn_decorators, list):
            decorators_by_symbol[fn_name] = [
                item for item in fn_decorators if isinstance(item, str)
            ]

    api_handler_evidence: dict[str, list[str]] = {}
    if api_endpoints:
        for ep in api_endpoints:
            raw_handler = ep.get("handler_symbol")
            handler_symbol = raw_handler if isinstance(raw_handler, str) and raw_handler else None
            method = str(ep.get("method") or "ANY")
            route_path = str(ep.get("path") or "")
            summary = f"{method} {route_path}".strip()
            ep_evidence = (
                decorators_by_symbol.get(handler_symbol, []) if handler_symbol else []
            ) or ([summary] if summary else ["API endpoint"])
            add_finding(
                "api",
                "route_decorator",
                handler_symbol,
                "The function uses a recognized route decorator "
                "and is an API behavior extension point.",
                0.85,
                ep_evidence,
            )
            if handler_symbol:
                api_handler_evidence[handler_symbol] = ep_evidence
    else:
        for function in all_callable_details:
            if not isinstance(function, Mapping):
                continue

            name = function.get("name")
            if isinstance(name, str) and name and _has_route_decorator(function):
                decorators = function.get("decorators", [])
                decorator_items = [item for item in decorators if isinstance(item, str)]

                add_finding(
                    "api",
                    "route_decorator",
                    name,
                    "The function uses a recognized route decorator "
                    "and is an API behavior extension point.",
                    0.85,
                    decorator_items,
                )
                api_handler_evidence[name] = decorator_items

    for handler_symbol, evidence_items in api_handler_evidence.items():
        add_finding(
            "feature",
            "api_extension_point",
            handler_symbol,
            f"The API endpoint handler `{handler_symbol}` exposes a concrete extension surface.",
            0.65,
            evidence_items[:5] or [f"API handler: {handler_symbol}"],
        )

    for function in functions:
        if not isinstance(function, Mapping):
            continue
        name = function.get("name")
        if not isinstance(name, str) or not name or name.startswith("_"):
            continue
        nested = function.get("nested_functions", [])
        nested_names = (
            [item for item in nested if isinstance(item, str) and item]
            if isinstance(nested, list)
            else []
        )
        if nested_names:
            add_finding(
                "feature",
                "nested_helper_extension_point",
                name,
                (
                    "The public function defines nested helper functions, "
                    "indicating a structured extension point."
                ),
                0.60,
                [f"Nested functions: {', '.join(nested_names[:5])}"],
            )

    for cls in class_details:
        if not isinstance(cls, Mapping):
            continue
        cls_name = cls.get("name")
        if not isinstance(cls_name, str) or not cls_name or cls_name.startswith("_"):
            continue
        docstring = cls.get("docstring")
        methods = cls.get("methods", [])
        bases = cls.get("bases", [])
        public_methods = (
            [m for m in methods if isinstance(m, str) and m and not m.startswith("_")]
            if isinstance(methods, list)
            else []
        )
        has_doc = isinstance(docstring, str) and bool(docstring.strip())
        has_bases = isinstance(bases, list) and len(bases) > 0
        if has_doc and (len(public_methods) >= 2 or has_bases):
            evidence_items = []
            if public_methods:
                evidence_items.append(f"Public methods: {', '.join(public_methods[:5])}")
            if has_bases:
                evidence_items.append(f"Base classes: {', '.join(str(b) for b in bases[:5])}")
            add_finding(
                "feature",
                "public_class_extension_point",
                cls_name,
                (
                    "The documented public class exposes methods or "
                    "inheritance hooks suitable for extension."
                ),
                0.60,
                evidence_items,
            )

    for symbol, lines in group_by_function(source_evidence["sensitive_operations"]).items():
        add_finding(
            "security",
            "sensitive_operation",
            symbol,
            "The source contains a potentially dangerous execution "
            "or deserialization operation that warrants security review.",
            0.85,
            lines[:5],
        )

    for symbol, lines in group_by_function(source_evidence["database_operations"]).items():
        add_finding(
            "security",
            "database_operation",
            symbol,
            "Database execution calls were detected. Review query "
            "construction and parameter binding; their presence alone "
            "does not establish SQL injection.",
            0.70,
            lines[:5],
        )

    for symbol, lines in group_by_function(source_evidence["unsafe_file_operations"]).items():
        add_finding(
            "security",
            "untrusted_file_path",
            symbol,
            "A value derived from an input boundary appears to reach "
            "a filesystem operation. Review path normalization, "
            "containment checks, and traversal protections.",
            0.80,
            lines[:5],
        )

    loop_findings = _nested_loop_findings(source) if not size_error else []

    grouped_loops: dict[str | None, list[dict[str, Any]]] = {}
    for item in loop_findings:
        symbol = item["target_symbol"]
        grouped_loops.setdefault(symbol, []).append(item)

    for symbol, items in grouped_loops.items():
        line_numbers = {item["line"] for item in items if isinstance(item["line"], int)}
        evidence_items = _line_evidence(source, line_numbers)

        add_finding(
            "performance",
            "nested_loop",
            symbol,
            "Nested loops were detected in this scope. Review iteration "
            "cost and input-size behavior before proposing optimization.",
            0.60,
            evidence_items[:5] or [f"Nested loop count: {len(items)}"],
        )

    return findings
