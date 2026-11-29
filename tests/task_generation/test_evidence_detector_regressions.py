
import pytest

from repoforge.task_generation.evidence_detector import detect_category_evidence


def analyze(source):
    return detect_category_evidence(
        {
            "path": "src/example.py",
            "source_excerpt": source,
            "function_details": [],
        }
    )


def categories(findings):
    return {finding["category"] for finding in findings}


def test_detects_todo_in_comment():
    findings = analyze("# TODO: implement input validation")
    assert "bug_fix" in categories(findings)


def test_ignores_todo_inside_normal_string():
    findings = analyze('message = "TODO: implement this later"')
    assert "bug_fix" not in categories(findings)


def test_ignores_eval_inside_regex_definition():
    source = """
import re

pattern = re.compile(r"\\b(eval|exec|pickle\\.loads)\\b")
"""
    findings = analyze(source)
    assert "security" not in categories(findings)


@pytest.mark.parametrize(
    "source",
    [
        'result = eval("1 + 1")',
        'exec("print(1)")',
        'import pickle\nresult = pickle.loads(payload)',
    ],
)
def test_detects_actual_sensitive_operations(source):
    findings = analyze(source)
    assert "security" in categories(findings)


def test_generic_execute_method_is_not_automatically_security():
    source = """
class Service:
    def execute(self, payload):
        return payload
"""
    findings = analyze(source)
    assert "security" not in categories(findings)


def test_database_cursor_execute_triggers_security_review():
    source = """
def run_query(cursor, query):
    cursor.execute(query)
"""
    findings = analyze(source)
    assert "security" in categories(findings)


def test_malformed_python_source_does_not_crash():
    findings = analyze("def broken(:\n    eval(")
    assert isinstance(findings, list)


def test_detects_evidence_beyond_12kb_excerpt_limit(tmp_path):
    from repoforge.intelligence.ast_analyzer import analyze_python_repository
    from repoforge.task_generation.context_builder import build_context

    padding = "\n".join(
        f"def helper_{index}(value):\n    return value + {index}\n"
        for index in range(300)
    )
    tail = (
        "\ndef late_handler(request):\n"
        "    def inner_runner():\n"
        "        for x in range(3):\n"
        "            for y in range(3):\n"
        "                pass\n"
        "        return eval('1 + 1')\n"
        "    return inner_runner()\n"
    )
    source = padding + tail
    assert len(source) > 12000

    target_file = tmp_path / "large_module.py"
    target_file.write_text(source, encoding="utf-8")

    ast_report = analyze_python_repository(str(tmp_path))
    report = {
        "repository": tmp_path.name,
        "summary": {"languages": {"Python": 1}, "total_files": 1, "functions": 302, "classes": 0},
        "frameworks": [],
        "dependencies": [],
        "code_analysis": ast_report["files"],
    }

    context = build_context(tmp_path, report)
    candidate = context["candidate_files"][0]
    assert len(candidate["source_excerpt"]) <= 12000

    findings = detect_category_evidence(candidate)
    assert any(
        f["category"] == "security"
        and f["evidence_type"] == "sensitive_operation"
        and f["target_symbol"] == "inner_runner"
        for f in findings
    )
    assert any(
        f["category"] == "performance"
        and f["evidence_type"] == "nested_loop"
        and f["target_symbol"] == "inner_runner"
        for f in findings
    )


def test_oversized_file_is_handled_explicitly(tmp_path):
    big_file = tmp_path / "huge.py"
    big_file.write_text("# " + ("x" * 1_000_050), encoding="utf-8")

    findings = detect_category_evidence({
        "path": "huge.py",
        "repository_path": str(tmp_path),
        "source_excerpt": "eval('1')",
        "function_details": [],
    })
    assert findings == []


def test_taint_analysis_is_scoped_per_function():
    source = """
def untrusted_endpoint(data):
    return data

def safe_reader():
    data = "config.json"
    with open(data) as handle:
        return handle.read()
"""
    findings = analyze(source)
    assert not any(
        f["evidence_type"] == "untrusted_file_path"
        for f in findings
    )


def test_taint_analysis_flags_untrusted_path_and_ignores_safe_constructed_path():
    source = """
from pathlib import Path

def unsafe_loader(request):
    target_path = request.filename
    return open(target_path).read()

def safe_loader(data):
    safe_path = Path("/srv/app") / "settings.json"
    return safe_path.read_text()
"""
    findings = analyze(source)
    unsafe_findings = [
        f for f in findings
        if f["evidence_type"] == "untrusted_file_path"
    ]
    assert len(unsafe_findings) == 1
    assert unsafe_findings[0]["target_symbol"] == "unsafe_loader"


def test_evidence_targeting_associates_enclosing_function_and_preserves_module_level():
    source = """
# TODO: module-level task

def db_worker(cursor, query):
    # TODO: parameterize query
    cursor.execute(query)
"""
    findings = analyze(source)
    assert any(
        f["evidence_type"] == "incomplete_implementation_marker"
        and f["target_symbol"] is None
        for f in findings
    )
    assert any(
        f["evidence_type"] == "incomplete_implementation_marker"
        and f["target_symbol"] == "db_worker"
        for f in findings
    )
    assert any(
        f["evidence_type"] == "database_operation"
        and f["target_symbol"] == "db_worker"
        for f in findings
    )
