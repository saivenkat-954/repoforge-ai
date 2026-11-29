from repoforge.task_generation.evidence_detector import (
    detect_category_evidence,
)


def test_does_not_treat_existing_function_as_feature_opportunity():
    candidate = {
        "source_excerpt": "def calculate_total(items):\n    return sum(items)\n",
        "function_details": [
            {
                "name": "calculate_total",
                "line": 1,
                "end_line": 2,
                "parameters": ["items"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert not any(
        item["category"] == "feature"
        for item in findings
    )


def test_detects_incomplete_implementation_marker():
    candidate = {
        "source_excerpt": (
            "def process_data(data):\n"
            "    # TODO: implement validation\n"
            "    return data\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "bug_fix"
        and item["evidence_type"] == "incomplete_implementation_marker"
        for item in findings
    )


def test_detects_large_function_for_refactoring():
    candidate = {
        "source_excerpt": "def process():\n    pass\n",
        "function_details": [
            {
                "name": "process",
                "line": 1,
                "end_line": 60,
                "parameters": ["a", "b"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "refactoring"
        for item in findings
    )


def test_detects_api_route_decorator():
    candidate = {
        "source_excerpt": "@app.get('/users')\ndef get_users():\n    pass\n",
        "function_details": [
            {
                "name": "get_users",
                "line": 2,
                "end_line": 3,
                "parameters": [],
                "decorators": ["app.get('/users')"],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "api"
        and item["target_symbol"] == "get_users"
        for item in findings
    )


def test_generic_request_variable_is_not_a_security_finding():
    candidate = {
        "source_excerpt": (
            "def process(request):\n"
            "    return request.data\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert not any(
        item["category"] == "security"
        for item in findings
    )


def test_detects_nested_loops_as_performance_signal():
    candidate = {
        "source_excerpt": (
            "def compare(items, values):\n"
            "    for item in items:\n"
            "        for value in values:\n"
            "            print(item, value)\n"
        ),
        "function_details": [
            {
                "name": "compare",
                "line": 1,
                "end_line": 4,
                "parameters": ["items", "values"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "performance"
        and item["evidence_type"] == "nested_loop"
        and item["target_symbol"] == "compare"
        for item in findings
    )


def test_does_not_invent_feature_security_or_performance_findings():
    candidate = {
        "source_excerpt": (
            "def add(a, b):\n"
            "    return a + b\n"
        ),
        "function_details": [
            {
                "name": "add",
                "line": 1,
                "end_line": 2,
                "parameters": ["a", "b"],
                "decorators": [],
            }
        ],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    categories = {item["category"] for item in findings}

    assert "feature" not in categories
    assert "security" not in categories
    assert "performance" not in categories
    assert "api" not in categories


def test_detects_untrusted_input_reaching_open():
    candidate = {
        "source_excerpt": (
            "def read_user_file(request):\n"
            "    filename = request.filename\n"
            "    with open(filename) as handle:\n"
            "        return handle.read()\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "security"
        and item["evidence_type"] == "untrusted_file_path"
        for item in findings
    )


def test_does_not_flag_constant_file_path_as_security():
    candidate = {
        "source_excerpt": (
            "from pathlib import Path\n"
            "def read_config():\n"
            "    return Path('config.json').read_text()\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert not any(
        item["category"] == "security"
        and item["evidence_type"] == "untrusted_file_path"
        for item in findings
    )


def test_detects_database_execute_as_review_signal():
    candidate = {
        "source_excerpt": (
            "def load_user(cursor):\n"
            "    cursor.execute('SELECT * FROM users')\n"
        ),
        "function_details": [],
        "class_details": [],
    }

    findings = detect_category_evidence(candidate)

    assert any(
        item["category"] == "security"
        and item["evidence_type"] == "database_operation"
        for item in findings
    )
