import pytest

from repoforge.task_generation.schemas import CodingTask
from repoforge.task_generation.task_generator import (
    _build_target_context,
    _select_related_test_file,
    _select_target_details,
    generate_tasks,
)


@pytest.fixture
def repository_context():
    return {
        "repository": "sample-project",
        "candidate_files": [
            {
                "path": "src/app.py",
                "functions": ["main"],
                "classes": [],
            }
        ],
        "test_files": ["tests/test_app.py"],
    }


def test_generates_valid_coding_tasks(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["generated_count"] == 3
    assert len(result["tasks"]) == 3

    for task in result["tasks"]:
        validated = CodingTask.model_validate(task)
        assert validated.title
        assert validated.relevant_files


def test_generates_tasks_from_single_candidate_file(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["generated_count"] == 3
    assert all("src/app.py" in task["relevant_files"] for task in result["tasks"])


def test_includes_difficulty_and_diversity(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["diversity"]["total_tasks"] == 3

    for task in result["tasks"]:
        assert task["difficulty"] in {"easy", "medium", "hard"}
        assert "difficulty_assessment" in task
        assert "category" in task


def test_rejects_empty_candidate_files(repository_context):
    repository_context["candidate_files"] = []

    with pytest.raises(ValueError):
        generate_tasks(repository_context)


def test_rejects_invalid_task_count(repository_context):
    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=0)

    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=7)


def test_rejects_boolean_task_count(repository_context):
    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=True)


def test_skips_duplicate_tasks(repository_context):
    existing_tasks = [
        {
            "task_id": "existing-1",
            "title": "Extend functionality in app.py",
            "description": (
                "Implement a meaningful extension to the existing "
                "functionality in src/app.py. Preserve existing behavior "
                "while adding clearly defined and testable capabilities."
            ),
        }
    ]

    result = generate_tasks(
        repository_context,
        count=1,
        existing_tasks=existing_tasks,
    )

    assert result["skipped_duplicates"] == 1
    assert result["generated_count"] == 1

    # The generator should continue and find a unique alternative.
    assert result["tasks"][0]["title"] != existing_tasks[0]["title"]


def test_generator_skips_near_duplicate_before_validation(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    source_text = "def alpha_worker(a, b, c, d, e, f, g):\n    return a + b\n"
    (src_dir / "alpha.py").write_text(source_text, encoding="utf-8")

    context = {
        "repository": "dup-refactor",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/alpha.py",
                "repository_path": str(tmp_path),
                "functions": ["alpha_worker"],
                "classes": [],
                "function_details": [
                    {
                        "name": "alpha_worker",
                        "line": 1,
                        "end_line": 2,
                        "parameters": ["a", "b", "c", "d", "e", "f", "g"],
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": source_text,
            },
        ],
        "test_files": [],
        "test_file_details": [],
    }

    first_run = generate_tasks(context, count=1)
    assert first_run["generated_count"] == 1

    # Passing the same target/file task as existing_tasks must be skipped before validation.
    second_run = generate_tasks(
        context,
        count=1,
        existing_tasks=first_run["tasks"],
    )
    assert second_run["skipped_duplicates"] >= 1
    assert second_run["rejected_count"] == 0


def test_generated_tasks_with_distinct_symbols_pass_validation(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "billing.py").write_text(
        "def calculate_invoice_totals(\n"
        "    subtotal, tax_rate, discount, currency, region, customer_tier, rounding_mode\n"
        "):\n"
        '    """Compute final invoice totals across regional tax rules and tier discounts."""\n'
        "    return subtotal\n",
        encoding="utf-8",
    )
    (src_dir / "ingestion.py").write_text(
        "def parse_external_payload(request):\n"
        '    """Read uploaded user payload from request."""\n'
        "    return open(request.filename).read()\n",
        encoding="utf-8",
    )

    context = {
        "repository": "distinct-tasks",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/billing.py",
                "repository_path": str(tmp_path),
                "functions": ["calculate_invoice_totals"],
                "classes": [],
                "function_details": [
                    {
                        "name": "calculate_invoice_totals",
                        "line": 1,
                        "end_line": 3,
                        "parameters": [
                            "subtotal",
                            "tax_rate",
                            "discount",
                            "currency",
                            "region",
                            "customer_tier",
                            "rounding_mode",
                        ],
                        "docstring": (
                            "Compute final invoice totals across regional tax rules "
                            "and tier discounts."
                        ),
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (src_dir / "billing.py").read_text(encoding="utf-8"),
            },
            {
                "path": "src/ingestion.py",
                "repository_path": str(tmp_path),
                "functions": ["parse_external_payload"],
                "classes": [],
                "function_details": [
                    {
                        "name": "parse_external_payload",
                        "line": 1,
                        "end_line": 3,
                        "parameters": ["request"],
                        "docstring": "Read uploaded user payload from request.",
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (src_dir / "ingestion.py").read_text(encoding="utf-8"),
            },
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(context, count=2)
    assert result["generated_count"] == 2
    assert result["verified_count"] == 2
    assert result["rejected_count"] == 0


def test_category_balancing_and_no_fabricated_categories(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "service.py").write_text(
        "def process_items(request, a, b, c, d, e, f):\n"
        "    # TODO: handle edge case\n"
        "    for x in request.items:\n"
        "        for y in x:\n"
        "            pass\n"
        "    return open(request.filename).read()\n",
        encoding="utf-8",
    )

    context = {
        "repository": "balanced-repo",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/service.py",
                "repository_path": str(tmp_path),
                "functions": ["process_items"],
                "classes": [],
                "function_details": [
                    {
                        "name": "process_items",
                        "line": 1,
                        "end_line": 6,
                        "parameters": ["request", "a", "b", "c", "d", "e", "f"],
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (src_dir / "service.py").read_text(encoding="utf-8"),
            }
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(context, count=4)
    categories = [task["category"] for task in result["tasks"]]
    # Evidence exists for bug_fix, refactoring, security, performance — never api/feature.
    assert len(set(categories)) == 4
    assert set(categories) == {"bug_fix", "refactoring", "security", "performance"}


def test_generate_tasks_selects_class_method_targets_and_related_test():
    repository_context = {
        "repository": "demo",
        "languages": ["Python"],
        "frameworks": ["FastAPI", "Pytest"],
        "candidate_files": [
            {
                "path": "src/orders.py",
                "language": "Python",
                "functions": [],
                "classes": ["OrderService"],
                "function_details": [],
                "class_details": [
                    {
                        "name": "OrderService",
                        "line": 1,
                        "end_line": 10,
                        "methods": ["create_order"],
                        "method_details": [
                            {
                                "name": "create_order",
                                "line": 3,
                                "end_line": 8,
                                "parameters": ["self", "payload"],
                                "decorators": ['router.post("/orders")'],
                                "return_annotation": "dict",
                                "docstring": "Create a new order.",
                            }
                        ],
                    }
                ],
                "imports": ["fastapi"],
                "source_excerpt": (
                    "class OrderService:\n"
                    '    @router.post("/orders")\n'
                    "    def create_order(self, payload):\n"
                    "        # TODO: validate payload\n"
                    "        return payload\n"
                ),
            }
        ],
        "test_files": ["tests/test_flow.py"],
        "test_file_details": [
            {
                "path": "tests/test_flow.py",
                "functions": ["test_create_order"],
                "classes": [],
                "imports": [],
                "source_excerpt": "def test_create_order():\n    assert create_order({}) == {}\n",
            }
        ],
    }

    result = generate_tasks(repository_context, count=2)
    tasks = result["tasks"]

    assert len(tasks) >= 1
    method_tasks = [
        t for t in tasks if t.get("evidence", {}).get("target_symbol") == "create_order"
    ]
    assert method_tasks
    assert "src/orders.py" in method_tasks[0]["relevant_files"]
    assert "tests/test_flow.py" in method_tasks[0]["relevant_files"]


def test_select_related_test_file_matches_via_class_details_methods():
    candidate = {
        "path": "src/billing.py",
        "functions": [],
        "classes": [],
        "class_details": [
            {
                "name": "InvoiceProcessor",
                "methods": ["reconcile_invoice"],
            }
        ],
    }
    test_file_details = [
        {
            "path": "tests/test_suite_a.py",
            "functions": ["test_reconcile_invoice"],
            "imports": [],
            "source_excerpt": "def test_reconcile_invoice():\n    reconcile_invoice()\n",
        },
        {
            "path": "tests/test_unrelated.py",
            "functions": ["test_other"],
            "imports": [],
            "source_excerpt": "def test_other():\n    pass\n",
        },
    ]

    selected = _select_related_test_file(candidate, test_file_details)

    assert selected == "tests/test_suite_a.py"


def test_generate_tasks_compatible_with_minimal_baseline_context():
    baseline_context = {
        "repository": "minimal-repo",
        "languages": ["Python"],
        "candidate_files": [
            {
                "path": "app.py",
                "functions": ["run_job"],
                "classes": [],
                "imports": [],
            }
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(baseline_context, count=1)

    assert result["generated_count"] == 1
    assert len(result["tasks"]) == 1
    task = result["tasks"][0]
    CodingTask.model_validate(task)
    assert task["relevant_files"] == ["app.py"]
    assert result["generation_mode"] == "legacy_templates"


def test_select_target_details_class_qualified_method_and_interfaces_structs():
    candidate = {
        "function_details": [],
        "class_details": [
            {
                "name": "AlphaService",
                "methods": ["process"],
                "method_details": [
                    {"name": "process", "line": 2, "end_line": 5, "parameters": ["self"]}
                ],
            },
            {
                "name": "BetaService",
                "methods": ["process"],
                "method_details": [
                    {"name": "process", "line": 10, "end_line": 15, "parameters": ["self"]}
                ],
            },
        ],
        "interfaces": [{"name": "StoragePort", "line": 20, "end_line": 24, "methods": ["save"]}],
        "structs": [{"name": "OrderRecord", "line": 26, "end_line": 30, "fields": ["id"]}],
    }

    method_target = _select_target_details(
        candidate,
        0,
        finding={"target_symbol": "process", "parent_class": "BetaService"},
    )
    assert method_target is not None
    assert method_target["kind"] == "method"
    assert method_target["parent_class"] == "BetaService"
    assert method_target["line"] == 10
    assert "Target method: `BetaService.process` (parent class: `BetaService`)." in (
        _build_target_context(method_target)
    )

    iface_target = _select_target_details(candidate, 0, finding={"target_symbol": "StoragePort"})
    assert iface_target is not None
    assert iface_target["kind"] == "interface"
    assert "Target interface: `StoragePort`." in _build_target_context(iface_target)

    struct_target = _select_target_details(candidate, 0, finding={"target_symbol": "OrderRecord"})
    assert struct_target is not None
    assert struct_target["kind"] == "struct"
    assert "Target struct: `OrderRecord`." in _build_target_context(struct_target)


def test_build_target_context_and_description_surface_rich_metadata():
    fn_target = {
        "kind": "function",
        "name": "fetch_records",
        "async": True,
        "line": 4,
        "end_line": 18,
        "parameters": ["client", "limit"],
        "return_annotation": "list[dict]",
        "decorators": ['router.get("/records")'],
        "nested_functions": ["_normalize_row"],
        "docstring": "Fetch records asynchronously.",
    }
    fn_context = _build_target_context(fn_target)
    assert "Asynchronous callable." in fn_context
    assert "Return annotation: list[dict]." in fn_context
    assert 'Decorators: router.get("/records").' in fn_context
    assert "Nested functions: _normalize_row." in fn_context

    cls_target = {
        "kind": "class",
        "name": "RecordService",
        "line": 20,
        "end_line": 45,
        "bases": ["BaseService"],
        "methods": ["fetch", "save"],
        "docstring": "Manage records.",
    }
    cls_context = _build_target_context(cls_target)
    assert "Discovered methods: fetch, save." in cls_context

    repository_context = {
        "repository": "async-api",
        "languages": ["Python"],
        "candidate_files": [
            {
                "path": "src/records.py",
                "language": "Python",
                "functions": ["fetch_records"],
                "classes": [],
                "function_details": [fn_target],
                "class_details": [],
                "source_excerpt": (
                    '@router.get("/records")\n'
                    "async def fetch_records(client, limit) -> list[dict]:\n"
                    "    def _normalize_row(row):\n"
                    "        return row\n"
                    "    return []\n"
                ),
            }
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(repository_context, count=1)
    description = result["tasks"][0]["description"]
    assert "Asynchronous callable." in description
    assert "Return annotation: list[dict]." in description
    assert 'Decorators: router.get("/records").' in description
    assert "Nested functions: _normalize_row." in description


def test_generate_tasks_includes_local_dependencies_and_related_test_in_relevant_files(tmp_path):
    src_dir = tmp_path / "src"
    tests_dir = tmp_path / "tests"
    src_dir.mkdir()
    tests_dir.mkdir()
    (src_dir / "service.py").write_text(
        "def run_billing(cursor):\n"
        "    # TODO: parameterize query\n"
        "    cursor.execute('SELECT 1')\n",
        encoding="utf-8",
    )
    (src_dir / "models.py").write_text("class Invoice:\n    pass\n", encoding="utf-8")
    (src_dir / "utils.py").write_text("def fmt():\n    return ''\n", encoding="utf-8")
    (src_dir / "extra.py").write_text("X = 1\n", encoding="utf-8")
    (tests_dir / "test_billing.py").write_text(
        "def test_run_billing():\n    assert run_billing(None) is None\n", encoding="utf-8"
    )

    repository_context = {
        "repository": "deps-repo",
        "repository_path": str(tmp_path),
        "languages": ["Python"],
        "candidate_files": [
            {
                "path": "src/service.py",
                "repository_path": str(tmp_path),
                "language": "Python",
                "functions": ["run_billing"],
                "classes": [],
                "function_details": [
                    {
                        "name": "run_billing",
                        "line": 1,
                        "end_line": 3,
                        "parameters": ["cursor"],
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "local_dependencies": [
                    "../outside.py",
                    "src/missing.py",
                    "src/models.py",
                    "src/utils.py",
                    "src/extra.py",
                ],
                "source_excerpt": (src_dir / "service.py").read_text(encoding="utf-8"),
            }
        ],
        "test_files": ["tests/test_billing.py"],
        "test_file_details": [
            {
                "path": "tests/test_billing.py",
                "functions": ["test_run_billing"],
                "imports": [],
                "source_excerpt": "def test_run_billing():\n    assert run_billing(None) is None\n",
            }
        ],
    }

    result = generate_tasks(repository_context, count=1)
    task = result["tasks"][0]

    assert task["relevant_files"] == [
        "src/service.py",
        "tests/test_billing.py",
        "src/models.py",
        "src/utils.py",
    ]
    assert "Related test file: tests/test_billing.py" in task["description"]


def test_api_task_parameterizes_endpoint_signature_evidence_and_related_test():
    repository_context = {
        "repository": "orders-api",
        "languages": ["Python"],
        "frameworks": ["FastAPI", "Pytest"],
        "candidate_files": [
            {
                "path": "src/orders.py",
                "language": "Python",
                "functions": [],
                "classes": ["OrderService"],
                "function_details": [],
                "class_details": [
                    {
                        "name": "OrderService",
                        "line": 1,
                        "end_line": 10,
                        "methods": ["create_order"],
                        "method_details": [
                            {
                                "name": "create_order",
                                "line": 3,
                                "end_line": 8,
                                "parameters": ["self", "payload", "customer_id"],
                                "decorators": ['router.post("/orders")'],
                                "return_annotation": "OrderResponse",
                                "docstring": "Create a new order record.",
                            }
                        ],
                    }
                ],
                "api_endpoints": [
                    {
                        "method": "POST",
                        "path": "/orders",
                        "handler_symbol": "create_order",
                    }
                ],
                "imports": ["fastapi"],
                "source_excerpt": (
                    "class OrderService:\n"
                    '    @router.post("/orders")\n'
                    "    def create_order(self, payload, customer_id) -> OrderResponse:\n"
                    "        return OrderResponse()\n"
                ),
            }
        ],
        "test_files": ["tests/test_orders.py"],
        "test_file_details": [
            {
                "path": "tests/test_orders.py",
                "functions": ["test_create_order"],
                "classes": [],
                "imports": [],
                "source_excerpt": (
                    "def test_create_order():\n"
                    "    assert OrderService().create_order({}, 1) is not None\n"
                ),
            }
        ],
    }

    result = generate_tasks(repository_context, count=1)
    assert result["generated_count"] == 1
    task = result["tasks"][0]
    CodingTask.model_validate(task)

    assert task["category"] == "api"
    assert (
        "accepting (self, payload, customer_id) and returning `OrderResponse`"
        in (task["description"])
    )
    assert "POST /orders" in task["description"]
    assert any("POST /orders" in req for req in task["requirements"])
    assert any("`create_order`" in req and "`orders.py`" in req for req in task["requirements"])
    assert any("POST /orders" in crit["description"] for crit in task["acceptance_criteria"])
    assert any("POST /orders" in scen for scen in task["test_scenarios"])
    assert any("tests/test_orders.py" in scen for scen in task["test_scenarios"])
    assert "tests/test_orders.py" in task["relevant_files"]
    assert task["evidence"]["evidence_items"] == ['router.post("/orders")']


def test_adversarial_secret_redaction_and_capping_in_description_and_evidence():
    long_docstring = (
        "Authenticate upstream service using "
        "api_key=sk_live_adversarial_987654, "
        "Bearer eyJhbGciOiJIUzI1NiJ9.adversarial_jwt, "
        "and https://svc_user:sup3r_s3cr3t_pass@auth.internal.example/token. "
        + ("padding_context " * 25)
        + "trailing_doc_marker_end"
    )
    assert len(long_docstring) > 400

    long_todo_line = (
        "    # TODO: rotate token=tok_adversarial_12345 "
        "password=pw_adversarial_67890 " + ("extra_detail " * 20) + "trailing_evidence_marker_end"
    )
    assert len(long_todo_line) > 240

    repository_context = {
        "repository": "secret-redaction-repo",
        "languages": ["Python"],
        "candidate_files": [
            {
                "path": "src/auth_client.py",
                "language": "Python",
                "functions": ["sync_credentials"],
                "classes": [],
                "function_details": [
                    {
                        "name": "sync_credentials",
                        "line": 1,
                        "end_line": 5,
                        "parameters": ["client"],
                        "return_annotation": "bool",
                        "docstring": long_docstring,
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (
                    f"def sync_credentials(client) -> bool:\n{long_todo_line}\n    return True\n"
                ),
            }
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(repository_context, count=1)
    assert result["generated_count"] == 1
    task = result["tasks"][0]
    CodingTask.model_validate(task)

    description = task["description"]
    evidence_items = task["evidence"]["evidence_items"]
    assert evidence_items

    raw_secrets = (
        "sk_live_adversarial_987654",
        "eyJhbGciOiJIUzI1NiJ9.adversarial_jwt",
        "sup3r_s3cr3t_pass",
        "tok_adversarial_12345",
        "pw_adversarial_67890",
    )
    for secret in raw_secrets:
        assert secret not in description
        assert all(secret not in item for item in evidence_items)

    assert "[REDACTED]" in description
    assert "trailing_doc_marker_end" not in description
    assert "..." in description

    for item in evidence_items:
        assert len(item) <= 240
    assert any("[REDACTED]" in item for item in evidence_items)
    assert any(item.endswith("...") for item in evidence_items)
    assert all("trailing_evidence_marker_end" not in item for item in evidence_items)


def test_legacy_templates_fallback_preserves_coding_task_contracts():
    baseline_context = {
        "repository": "legacy-fallback-repo",
        "languages": ["Python"],
        "candidate_files": [
            {
                "path": "src/worker.py",
                "functions": ["run_pipeline"],
                "classes": [],
                "imports": [],
            }
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(baseline_context, count=3)

    assert result["generation_mode"] == "legacy_templates"
    assert result["generated_count"] == 3
    assert len(result["tasks"]) == 3
    for task in result["tasks"]:
        validated = CodingTask.model_validate(task)
        assert validated.relevant_files == ["src/worker.py"]
        assert task.get("evidence") is None
