
import ast
from pathlib import Path


MAX_FILE_SIZE = 1_000_000


class PythonASTAnalyzer:
    """Extract structured implementation evidence from Python files."""

    @staticmethod
    def _function_metadata(node, source: str) -> dict:
        """Extract detailed metadata for a function or async function."""

        arguments = node.args

        parameters = [
            argument.arg
            for argument in (
                arguments.posonlyargs
                + arguments.args
                + arguments.kwonlyargs
            )
        ]

        if arguments.vararg:
            parameters.append(f"*{arguments.vararg.arg}")

        if arguments.kwarg:
            parameters.append(f"**{arguments.kwarg.arg}")

        return_annotation = (
            ast.get_source_segment(source, node.returns)
            if node.returns
            else None
        )

        return {
            "name": node.name,
            "line": node.lineno,
            "end_line": node.end_lineno,
            "async": isinstance(node, ast.AsyncFunctionDef),
            "parameters": parameters,
            "docstring": ast.get_docstring(node),
            "return_annotation": return_annotation,
            "decorators": [
                ast.get_source_segment(source, decorator)
                or ast.dump(decorator)
                for decorator in node.decorator_list
            ],
        }

    def analyze_file(self, file_path: Path) -> dict:
        result = {
            "file": file_path.name,
            "functions": [],
            "classes": [],
            "imports": [],
            "errors": [],
        }

        try:
            if file_path.stat().st_size > MAX_FILE_SIZE:
                result["errors"].append(
                    "File exceeds analysis size limit"
                )
                return result

            source = file_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(file_path))

            for node in ast.walk(tree):

                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    result["functions"].append(
                        self._function_metadata(node, source)
                    )

                elif isinstance(node, ast.ClassDef):
                    method_nodes = [
                        child
                        for child in node.body
                        if isinstance(
                            child,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                    ]

                    result["classes"].append({
                        "name": node.name,
                        "line": node.lineno,
                        "end_line": node.end_lineno,
                        "methods": [
                            method.name for method in method_nodes
                        ],
                        "method_details": [
                            self._function_metadata(method, source)
                            for method in method_nodes
                        ],
                        "bases": [
                            ast.get_source_segment(source, base)
                            or ast.dump(base)
                            for base in node.bases
                        ],
                        "docstring": ast.get_docstring(node),
                    })

                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        result["imports"].append(alias.name)

                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        result["imports"].append(node.module)

        except (SyntaxError, UnicodeDecodeError, OSError) as error:
            result["errors"].append(str(error))

        result["functions"].sort(
            key=lambda item: (item["line"], item["name"])
        )

        result["classes"].sort(
            key=lambda item: (item["line"], item["name"])
        )

        result["imports"] = sorted(set(result["imports"]))

        return result


def analyze_python_repository(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    analyzer = PythonASTAnalyzer()

    results = []

    ignored = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
    }

    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)

        if any(part in ignored for part in relative.parts):
            continue

        result = analyzer.analyze_file(path)
        result["path"] = relative.as_posix()
        results.append(result)

    return {
        "total_python_files": len(results),
        "total_functions": sum(
            len(item["functions"]) for item in results
        ),
        "total_classes": sum(
            len(item["classes"]) for item in results
        ),
        "files": results,
    }
