import ast
from pathlib import Path
from typing import Any

from repoforge.intelligence.file_discovery import (
    MAX_FILE_SIZE,
    is_within_root,
    iter_repository_files,
)


def _check_module_candidates(
    base_dir: Path,
    parts: list[str],
    resolved_root: Path,
) -> str | None:
    """Resolve module parts to a repository-relative Python file path if present."""
    if not parts:
        return None

    candidates = (
        base_dir.joinpath(*parts).with_suffix(".py"),
        base_dir.joinpath(*parts, "__init__.py"),
    )
    for candidate in candidates:
        if is_within_root(candidate, resolved_root) and candidate.is_file():
            try:
                return candidate.resolve(strict=False).relative_to(resolved_root).as_posix()
            except ValueError:
                return None
    return None


def _resolve_python_import(
    repo_root: Path | None,
    file_path: Path,
    module: str | None,
    names: list[str],
    level: int,
) -> str | None:
    """Resolve a Python import to a safe repository-relative file path when local."""
    if repo_root is None:
        return None

    resolved_root = repo_root.resolve()
    if not is_within_root(file_path, resolved_root):
        return None

    if level > 0:
        base_dir = file_path.parent
        for _ in range(level - 1):
            base_dir = base_dir.parent

        if not is_within_root(base_dir, resolved_root):
            return None

        if module:
            return _check_module_candidates(base_dir, module.split("."), resolved_root)

        for name in names:
            if name == "*":
                continue
            resolved = _check_module_candidates(base_dir, name.split("."), resolved_root)
            if resolved:
                return resolved

        init_candidate = base_dir / "__init__.py"
        if is_within_root(init_candidate, resolved_root) and init_candidate.is_file():
            try:
                return init_candidate.resolve(strict=False).relative_to(resolved_root).as_posix()
            except ValueError:
                return None
        return None

    if not module:
        return None

    search_roots = [resolved_root]
    src_root = resolved_root / "src"
    if src_root.is_dir() and is_within_root(src_root, resolved_root):
        search_roots.append(src_root)

    parts = module.split(".")
    for search_root in search_roots:
        resolved = _check_module_candidates(search_root, parts, resolved_root)
        if resolved:
            return resolved
        if len(names) == 1 and names[0] != "*":
            resolved = _check_module_candidates(
                search_root,
                parts + names[0].split("."),
                resolved_root,
            )
            if resolved:
                return resolved

    return None


class PythonASTAnalyzer:
    """Extract structured implementation evidence from Python files."""

    @staticmethod
    def _function_metadata(
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        source: str,
    ) -> dict[str, Any]:
        """Extract detailed metadata for a function or async function."""

        arguments = node.args

        parameters = [
            argument.arg
            for argument in (arguments.posonlyargs + arguments.args + arguments.kwonlyargs)
        ]

        if arguments.vararg:
            parameters.append(f"*{arguments.vararg.arg}")

        if arguments.kwarg:
            parameters.append(f"**{arguments.kwarg.arg}")

        return_annotation = ast.get_source_segment(source, node.returns) if node.returns else None

        nested_nodes = [
            child
            for stmt in node.body
            for child in ast.walk(stmt)
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        nested_nodes.sort(key=lambda item: (item.lineno, item.name))
        nested_functions: list[str] = []
        for nested in nested_nodes:
            if nested.name not in nested_functions:
                nested_functions.append(nested.name)

        return {
            "name": node.name,
            "line": node.lineno,
            "end_line": node.end_lineno,
            "async": isinstance(node, ast.AsyncFunctionDef),
            "parameters": parameters,
            "docstring": ast.get_docstring(node),
            "return_annotation": return_annotation,
            "decorators": [
                ast.get_source_segment(source, decorator) or ast.dump(decorator)
                for decorator in node.decorator_list
            ],
            "nested_functions": nested_functions,
        }

    def analyze_file(
        self,
        file_path: Path,
        repo_root: Path | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "file": file_path.name,
            "functions": [],
            "classes": [],
            "imports": [],
            "import_details": [],
            "errors": [],
        }

        try:
            if file_path.stat().st_size > MAX_FILE_SIZE:
                result["errors"].append("File exceeds analysis size limit")
                return result

            source = file_path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=str(file_path))

            for node in tree.body:
                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    result["functions"].append(self._function_metadata(node, source))

                elif isinstance(node, ast.ClassDef):
                    method_nodes = [
                        child
                        for child in node.body
                        if isinstance(
                            child,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                    ]

                    result["classes"].append(
                        {
                            "name": node.name,
                            "line": node.lineno,
                            "end_line": node.end_lineno,
                            "methods": [method.name for method in method_nodes],
                            "method_details": [
                                self._function_metadata(method, source) for method in method_nodes
                            ],
                            "bases": [
                                ast.get_source_segment(source, base) or ast.dump(base)
                                for base in node.bases
                            ],
                            "docstring": ast.get_docstring(node),
                        }
                    )

            for walk_node in ast.walk(tree):
                if isinstance(walk_node, ast.Import):
                    for alias in walk_node.names:
                        result["imports"].append(alias.name)
                        result["import_details"].append(
                            {
                                "module": alias.name,
                                "names": [alias.name],
                                "level": 0,
                                "is_relative": False,
                                "resolved_path": _resolve_python_import(
                                    repo_root,
                                    file_path,
                                    alias.name,
                                    [alias.name],
                                    0,
                                ),
                            }
                        )

                elif isinstance(walk_node, ast.ImportFrom):
                    names = [alias.name for alias in walk_node.names]
                    level = walk_node.level or 0
                    if walk_node.module:
                        result["imports"].append(walk_node.module)
                    elif level > 0:
                        for alias_name in names:
                            if alias_name != "*":
                                result["imports"].append(alias_name)

                    result["import_details"].append(
                        {
                            "module": walk_node.module,
                            "names": names,
                            "level": level,
                            "is_relative": level > 0,
                            "resolved_path": _resolve_python_import(
                                repo_root,
                                file_path,
                                walk_node.module,
                                names,
                                level,
                            ),
                        }
                    )

        except (SyntaxError, UnicodeDecodeError, ValueError, OSError) as error:
            result["errors"].append(str(error))

        result["functions"].sort(key=lambda item: (item["line"], item["name"]))

        result["classes"].sort(key=lambda item: (item["line"], item["name"]))

        result["imports"] = sorted(set(result["imports"]))

        return result


def analyze_python_repository(repo_path: str) -> dict[str, Any]:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    analyzer = PythonASTAnalyzer()

    results = []

    for path in iter_repository_files(root):
        if path.suffix.lower() != ".py":
            continue

        relative = path.relative_to(root)
        result = analyzer.analyze_file(path, repo_root=root)
        result["path"] = relative.as_posix()
        results.append(result)

    return {
        "total_python_files": len(results),
        "total_functions": sum(len(item["functions"]) for item in results),
        "total_methods": sum(
            sum(len(cls.get("methods", [])) for cls in item["classes"]) for item in results
        ),
        "total_classes": sum(len(item["classes"]) for item in results),
        "files": results,
    }
