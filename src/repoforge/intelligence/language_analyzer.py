"""Deterministic, lightweight structural analyzers for non-Python languages."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from repoforge.intelligence.file_discovery import (
    IGNORED_DIRS as IGNORED_DIRS,
)
from repoforge.intelligence.file_discovery import (
    MAX_FILE_SIZE as MAX_FILE_SIZE,
)
from repoforge.intelligence.file_discovery import (
    iter_repository_files,
)

LANGUAGE_EXTENSIONS: dict[str, str] = {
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

_CONTROL_FLOW_KEYWORDS = {
    "if",
    "else",
    "for",
    "while",
    "switch",
    "catch",
    "return",
    "sizeof",
    "typeof",
    "new",
    "delete",
    "throw",
}


def _strip_comments_and_strings(source: str, *, backtick_escapes: bool = True) -> str:
    """Replace comments and string literals with spaces while preserving line count."""
    backtick_pattern = r"|`(?:\\[\s\S]|[^\\`])*`" if backtick_escapes else r"|`[^`]*`"
    pattern = re.compile(
        r"//[^\n]*"
        r"|/\*[\s\S]*?\*/" + backtick_pattern + r"|\"(?:\\.|[^\\\"])*\""
        r"|'(?:\\.|[^\\'])*'"
    )

    def _replacer(match: re.Match[str]) -> str:
        text = match.group(0)
        return "".join("\n" if ch == "\n" else " " for ch in text)

    return pattern.sub(_replacer, source)


def _find_block_end_line(lines: list[str], start_line: int) -> tuple[int, bool]:
    """
    Find the closing brace line for a block starting at or shortly after start_line.
    Returns (end_line, balanced).
    """
    depth = 0
    seen_open = False

    for line_idx in range(start_line - 1, len(lines)):
        line = lines[line_idx]
        for ch in line:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
                if seen_open and depth <= 0:
                    return line_idx + 1, True

    return start_line, not seen_open


def _has_balanced_braces(sanitized_source: str) -> bool:
    depth = 0
    for ch in sanitized_source:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _split_parameters(raw_params: str) -> list[str]:
    cleaned = raw_params.strip()
    if not cleaned or cleaned == "void":
        return []
    params = []
    for part in cleaned.split(","):
        token = part.strip()
        if not token:
            continue
        # Strip default values
        token = token.split("=", 1)[0].strip()
        # Strip TS/Go/Java/C type annotations where practical
        if ":" in token:
            token = token.split(":", 1)[0].strip()
        # For C/Java/Go typed params like "int count" or "ctx context.Context"
        parts = token.replace("*", " ").replace("&", " ").split()
        if parts:
            if len(parts) >= 2 and not parts[0].startswith(("...", "*")):
                name = (
                    parts[0] if parts[0].isidentifier() and parts[1].startswith("[") else parts[-1]
                )
            else:
                name = parts[0]
            name = name.rstrip("[]")
            if name:
                params.append(name)
    return params


def _analyze_js_ts(source: str, sanitized: str, language: str) -> dict[str, Any]:
    san_lines = sanitized.splitlines()
    functions: list[dict[str, Any]] = []
    classes: list[dict[str, Any]] = []
    interfaces: list[dict[str, Any]] = []
    type_aliases: list[dict[str, Any]] = []
    imports: set[str] = set()
    exports: set[str] = set()
    seen_funcs: set[tuple[str, int]] = set()

    # Imports
    for match in re.finditer(
        r"""\bimport[ \t]+"""
        r"""(?:(?:[^;{'"\n]{1,200}|[^;{'"\n]{0,100}\{[^};]{0,1000}\})[ \t]+from[ \t]+)?"""
        r"""['"]([^'"\n]+)['"]""",
        source,
    ):
        imports.add(match.group(1))
    for match in re.finditer(r"""require\(\s*['"]([^'"]+)['"]\s*\)""", source):
        imports.add(match.group(1))

    # Exports
    for match in re.finditer(
        r"""\bexport\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let|var|interface|type)\s+([A-Za-z_$][\w$]*)""",
        sanitized,
    ):
        exports.add(match.group(1))

    # TypeScript interfaces and type aliases
    if language == "TypeScript":
        for match in re.finditer(
            r"""\binterface\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*(?:extends\s+[^{]+)?\{""",
            sanitized,
        ):
            line = sanitized[: match.start()].count("\n") + 1
            end_line, _ = _find_block_end_line(san_lines, line)
            interfaces.append(
                {
                    "name": match.group(1),
                    "line": line,
                    "end_line": end_line,
                }
            )

        for match in re.finditer(
            r"""^\s*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*=""",
            sanitized,
            re.MULTILINE,
        ):
            line = sanitized[: match.start()].count("\n") + 1
            type_aliases.append(
                {
                    "name": match.group(1),
                    "line": line,
                }
            )

    # Classes and their methods
    for match in re.finditer(
        r"""\bclass\s+([A-Za-z_$][\w$]*)(?:\s+extends\s+([A-Za-z_$.][\w$.]*))?[^{]*\{""",
        sanitized,
    ):
        cls_name = match.group(1)
        base = match.group(2)
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        class_body = "\n".join(san_lines[line - 1 : end_line])
        method_details: list[dict[str, Any]] = []

        for m_match in re.finditer(
            r"""^[ \t]*(?:(?:public|private|protected|static|async)[ \t]+)*"""
            r"""([A-Za-z_$][\w$]*)[ \t]*\(([^)\n]*)\)[ \t]*(?::[ \t]*[^{\n;]+)?\{""",
            class_body,
            re.MULTILINE,
        ):
            m_name = m_match.group(1)
            if m_name in _CONTROL_FLOW_KEYWORDS:
                continue
            m_line = line + class_body[: m_match.start()].count("\n")
            m_end, _ = _find_block_end_line(san_lines, m_line)
            method_details.append(
                {
                    "name": m_name,
                    "line": m_line,
                    "end_line": m_end,
                    "async": "async" in m_match.group(0).split("(")[0],
                    "parameters": _split_parameters(m_match.group(2)),
                    "decorators": [],
                }
            )

        classes.append(
            {
                "name": cls_name,
                "line": line,
                "end_line": end_line,
                "methods": [m["name"] for m in method_details],
                "method_details": method_details,
                "bases": [base] if base else [],
            }
        )

    # Function declarations
    for match in re.finditer(
        r"""\b(async\s+)?function\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)\s*(?::\s*[^\{]+)?\{""",
        sanitized,
    ):
        name = match.group(2)
        line = sanitized[: match.start()].count("\n") + 1
        if (name, line) in seen_funcs:
            continue
        seen_funcs.add((name, line))
        end_line, _ = _find_block_end_line(san_lines, line)
        functions.append(
            {
                "name": name,
                "line": line,
                "end_line": end_line,
                "async": bool(match.group(1)),
                "parameters": _split_parameters(match.group(3)),
                "decorators": [],
            }
        )

    # Arrow functions assigned to variables
    for match in re.finditer(
        r"""\b(?:const|let|var)[ \t]+([A-Za-z_$][\w$]*)[ \t]*(?::[^=\n;]+)?=[ \t]*"""
        r"""(async[ \t]+)?(?:\(([^)\n]*)\)|([A-Za-z_$][\w$]*))[ \t]*(?::[^=\n;{]+)?=>""",
        sanitized,
    ):
        name = match.group(1)
        line = sanitized[: match.start()].count("\n") + 1
        if (name, line) in seen_funcs:
            continue
        seen_funcs.add((name, line))
        raw_params = match.group(3) if match.group(3) is not None else (match.group(4) or "")
        end_line, _ = _find_block_end_line(san_lines, line)
        functions.append(
            {
                "name": name,
                "line": line,
                "end_line": end_line,
                "async": bool(match.group(2)),
                "parameters": _split_parameters(raw_params),
                "decorators": [],
            }
        )

    return {
        "functions": sorted(functions, key=lambda item: (item["line"], item["name"])),
        "classes": sorted(classes, key=lambda item: (item["line"], item["name"])),
        "interfaces": sorted(interfaces, key=lambda item: (item["line"], item["name"])),
        "type_aliases": sorted(type_aliases, key=lambda item: (item["line"], item["name"])),
        "structs": [],
        "imports": sorted(imports),
        "exports": sorted(exports),
        "package": None,
        "namespaces": [],
    }


def _analyze_go(source: str, sanitized: str) -> dict[str, Any]:
    san_lines = sanitized.splitlines()
    functions: list[dict[str, Any]] = []
    structs: list[dict[str, Any]] = []
    interfaces: list[dict[str, Any]] = []
    imports: set[str] = set()
    package_name = None

    pkg_match = re.search(r"""^\s*package\s+([A-Za-z_]\w*)""", sanitized, re.MULTILINE)
    if pkg_match:
        package_name = pkg_match.group(1)

    for match in re.finditer(r"""^\s*import\s+"([^"]+)" """, source, re.MULTILINE | re.VERBOSE):
        imports.add(match.group(1))
    for block in re.finditer(r"""import\s*\(([\s\S]*?)\)""", source):
        for imp in re.finditer(r""""([^"]+)" """, block.group(1), re.VERBOSE):
            imports.add(imp.group(1))

    for match in re.finditer(
        r"""^\s*type\s+([A-Za-z_]\w*)\s+struct\s*\{""",
        sanitized,
        re.MULTILINE,
    ):
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        structs.append({"name": match.group(1), "line": line, "end_line": end_line})

    for match in re.finditer(
        r"""^\s*type\s+([A-Za-z_]\w*)\s+interface\s*\{""",
        sanitized,
        re.MULTILINE,
    ):
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        interfaces.append({"name": match.group(1), "line": line, "end_line": end_line})

    for match in re.finditer(
        r"""^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(([^)]*)\)""",
        sanitized,
        re.MULTILINE,
    ):
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        functions.append(
            {
                "name": match.group(1),
                "line": line,
                "end_line": end_line,
                "async": False,
                "parameters": _split_parameters(match.group(2)),
                "decorators": [],
            }
        )

    return {
        "functions": sorted(functions, key=lambda item: (item["line"], item["name"])),
        "classes": [],
        "interfaces": sorted(interfaces, key=lambda item: (item["line"], item["name"])),
        "type_aliases": [],
        "structs": sorted(structs, key=lambda item: (item["line"], item["name"])),
        "imports": sorted(imports),
        "exports": [],
        "package": package_name,
        "namespaces": [],
    }


def _analyze_java(source: str, sanitized: str) -> dict[str, Any]:
    san_lines = sanitized.splitlines()
    functions: list[dict[str, Any]] = []
    classes: list[dict[str, Any]] = []
    interfaces: list[dict[str, Any]] = []
    imports: set[str] = set()
    package_name = None

    pkg_match = re.search(r"""^\s*package\s+([A-Za-z_][\w.]*)\s*;""", sanitized, re.MULTILINE)
    if pkg_match:
        package_name = pkg_match.group(1)

    for match in re.finditer(
        r"""^\s*import\s+(?:static\s+)?([A-Za-z_][\w.*]*)\s*;""", sanitized, re.MULTILINE
    ):
        imports.add(match.group(1))

    for match in re.finditer(
        r"""\binterface\s+([A-Za-z_]\w*)[^{]*\{""",
        sanitized,
    ):
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        interfaces.append({"name": match.group(1), "line": line, "end_line": end_line})

    for match in re.finditer(
        r"""\bclass\s+([A-Za-z_]\w*)(?:\s+extends\s+([A-Za-z_][\w.]*))?[^{]*\{""",
        sanitized,
    ):
        cls_name = match.group(1)
        base = match.group(2)
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        class_body = "\n".join(san_lines[line - 1 : end_line])
        method_details: list[dict[str, Any]] = []

        for m_match in re.finditer(
            r"""^[ \t]*(?:(?:public|private|protected|static|final|"""
            r"""synchronized|abstract|default)[ \t]+)*"""
            r"""(?:[A-Za-z_][\w.<>\[\]]*(?:,[ \t]*[\w.<>\[\]]+)*[ \t]+)?"""
            r"""([A-Za-z_]\w*)[ \t]*\(([^)\n]*)\)[ \t]*(?:throws[ \t]+[^{\n;]+)?\{""",
            class_body,
            re.MULTILINE,
        ):
            m_name = m_match.group(1)
            if m_name in _CONTROL_FLOW_KEYWORDS:
                continue
            m_line = line + class_body[: m_match.start()].count("\n")
            m_end, _ = _find_block_end_line(san_lines, m_line)
            detail = {
                "name": m_name,
                "line": m_line,
                "end_line": m_end,
                "async": False,
                "parameters": _split_parameters(m_match.group(2)),
                "decorators": [],
            }
            method_details.append(detail)
            functions.append(detail)

        classes.append(
            {
                "name": cls_name,
                "line": line,
                "end_line": end_line,
                "methods": [m["name"] for m in method_details],
                "method_details": method_details,
                "bases": [base] if base else [],
            }
        )

    return {
        "functions": sorted(functions, key=lambda item: (item["line"], item["name"])),
        "classes": sorted(classes, key=lambda item: (item["line"], item["name"])),
        "interfaces": sorted(interfaces, key=lambda item: (item["line"], item["name"])),
        "type_aliases": [],
        "structs": [],
        "imports": sorted(imports),
        "exports": [],
        "package": package_name,
        "namespaces": [],
    }


def _analyze_c_cpp(source: str, sanitized: str, language: str) -> dict[str, Any]:
    san_lines = sanitized.splitlines()
    functions: list[dict[str, Any]] = []
    classes: list[dict[str, Any]] = []
    structs: list[dict[str, Any]] = []
    namespaces: set[str] = set()
    imports: set[str] = set()

    for match in re.finditer(r"""^\s*#\s*include\s+[<"]([^>"]+)[>"]""", source, re.MULTILINE):
        imports.add(match.group(1))

    if language == "C++":
        for match in re.finditer(
            r"""\bnamespace\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s*\{""", sanitized
        ):
            namespaces.add(match.group(1))

        for match in re.finditer(r"""\bclass\s+([A-Za-z_]\w*)[^{;]*\{""", sanitized):
            cls_name = match.group(1)
            line = sanitized[: match.start()].count("\n") + 1
            end_line, _ = _find_block_end_line(san_lines, line)
            classes.append(
                {
                    "name": cls_name,
                    "line": line,
                    "end_line": end_line,
                    "methods": [],
                    "method_details": [],
                    "bases": [],
                }
            )

    for match in re.finditer(r"""\bstruct\s+([A-Za-z_]\w*)[^{;]*\{""", sanitized):
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        structs.append({"name": match.group(1), "line": line, "end_line": end_line})

    for match in re.finditer(
        r"""^[ \t]*(?:[A-Za-z_][\w:*&<>]*(?:[ \t]+[\w:*&<>]+)*[ \t]+)?"""
        r"""([A-Za-z_]\w*(?:::[A-Za-z_]\w*)?)[ \t]*\(([^;{}\n]*)\)[ \t]*(?:const[ \t]*)?\{""",
        sanitized,
        re.MULTILINE,
    ):
        name = match.group(1)
        short_name = name.rsplit("::", 1)[-1]
        if short_name in _CONTROL_FLOW_KEYWORDS:
            continue
        line = sanitized[: match.start()].count("\n") + 1
        end_line, _ = _find_block_end_line(san_lines, line)
        functions.append(
            {
                "name": name,
                "line": line,
                "end_line": end_line,
                "async": False,
                "parameters": _split_parameters(match.group(2)),
                "decorators": [],
            }
        )

    return {
        "functions": sorted(functions, key=lambda item: (item["line"], item["name"])),
        "classes": sorted(classes, key=lambda item: (item["line"], item["name"])),
        "interfaces": [],
        "type_aliases": [],
        "structs": sorted(structs, key=lambda item: (item["line"], item["name"])),
        "imports": sorted(imports),
        "exports": [],
        "package": None,
        "namespaces": sorted(namespaces),
    }


def analyze_source_file(file_path: Path, language: str) -> dict[str, Any]:
    """Analyze a single non-Python source file using deterministic structural heuristics."""
    result: dict[str, Any] = {
        "file": file_path.name,
        "language": language,
        "analysis_mode": "heuristic_structural",
        "functions": [],
        "classes": [],
        "interfaces": [],
        "type_aliases": [],
        "structs": [],
        "imports": [],
        "exports": [],
        "package": None,
        "namespaces": [],
        "limitations": [
            f"Uses heuristic structural parsing for {language} rather than a full compiler AST."
        ],
        "errors": [],
    }

    try:
        if file_path.stat().st_size > MAX_FILE_SIZE:
            result["errors"].append("File exceeds analysis size limit")
            return result

        source = file_path.read_text(encoding="utf-8", errors="replace")
    except (UnicodeDecodeError, OSError) as error:
        result["errors"].append(str(error))
        return result

    sanitized = _strip_comments_and_strings(source, backtick_escapes=(language != "Go"))
    if not _has_balanced_braces(sanitized):
        result["errors"].append(
            "Unbalanced braces detected; structural extraction may be incomplete."
        )

    if language in {"JavaScript", "TypeScript"}:
        extracted = _analyze_js_ts(source, sanitized, language)
    elif language == "Go":
        extracted = _analyze_go(source, sanitized)
    elif language == "Java":
        extracted = _analyze_java(source, sanitized)
    elif language in {"C", "C++"}:
        extracted = _analyze_c_cpp(source, sanitized, language)
    else:
        result["limitations"].append(f"Unsupported language for structural analysis: {language}")
        return result

    result.update(extracted)
    return result


def analyze_multilanguage_repository(repo_path: str) -> dict[str, Any]:
    """Analyze supported non-Python source files in a repository."""
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    results: list[dict[str, Any]] = []

    for path in iter_repository_files(root):
        relative = path.relative_to(root)

        language = LANGUAGE_EXTENSIONS.get(path.suffix.lower())
        if not language:
            continue

        record = analyze_source_file(path, language)
        record["path"] = relative.as_posix()
        results.append(record)

    return {
        "total_files": len(results),
        "total_functions": sum(len(item["functions"]) for item in results),
        "total_classes": sum(len(item["classes"]) for item in results),
        "files": results,
    }
