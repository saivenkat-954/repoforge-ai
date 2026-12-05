import argparse
import json
import os
import subprocess
from pathlib import Path

import pytest

from repoforge import cli
from repoforge.verification.command_policy import CommandPolicyError, validate_command
from repoforge.verification.models import (
    BehavioralStatus,
    CommandSpec,
    ExecutionResult,
    SandboxStatus,
    StageStatus,
    TestDiscoveryStatus,
    VerificationStatus,
)
from repoforge.verification.reporting import export_verification_reports
from repoforge.verification.sandbox import (
    MAX_OUTPUT_CHARS,
    DockerSandboxProvider,
    SandboxProvider,
    _copy_repo_safely,
)
from repoforge.verification.test_discovery import (
    TestDiscoveryResult as DiscoveryResult,
)
from repoforge.verification.test_discovery import (
    discover_tests,
)
from repoforge.verification.verification_runner import (
    _resolve_task_symbols,
    verify_repository,
)


class FakeSandboxProvider(SandboxProvider):
    def __init__(self, available: bool = True, result: ExecutionResult | None = None):
        self._available = available
        self._result = result

    def is_available(self) -> bool:
        return self._available

    def execute(
        self,
        repository_path: Path,
        command: CommandSpec,
        timeout_seconds: int = 60,
    ) -> ExecutionResult:
        if self._result is not None:
            return self._result
        return ExecutionResult(
            command=command,
            execution_status=StageStatus.PASSED,
            exit_code=0,
            duration_seconds=0.12,
            stdout_summary="2 passed",
        )


def _valid_task_dict(relevant_file: str = "src/app.py") -> dict:
    return {
        "task_id": "RF-VAL001",
        "title": "Validate input boundary in app module",
        "description": (
            "Inspect input handling in `src/app.py` and reject malformed payloads "
            "before processing."
        ),
        "difficulty": "medium",
        "relevant_files": [relevant_file],
        "requirements": [
            "Reject empty payloads in `src/app.py`.",
            "Preserve existing valid payload handling.",
        ],
        "acceptance_criteria": [
            {"description": "Empty payloads raise ValueError in `src/app.py`."},
            {"description": "Valid payloads return the processed dictionary."},
        ],
        "test_scenarios": [
            "Pass an empty dictionary and assert ValueError is raised.",
            "Pass a valid dictionary and assert the expected result is returned.",
        ],
        "evidence": {"target_symbol": "process_payload"},
    }


def test_command_policy_allows_approved_and_rejects_unsafe():
    valid = CommandSpec(
        executable="python",
        args=["-m", "pytest", "-q"],
        working_dir=".",
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    assert validate_command(valid) == valid

    with pytest.raises(CommandPolicyError):
        validate_command(
            CommandSpec(
                executable="sh",
                args=["-c", "echo pwned"],
                framework="shell",
                language="Shell",
                docker_image="alpine",
            )
        )

    with pytest.raises(CommandPolicyError):
        validate_command(
            CommandSpec(
                executable="python",
                args=["-c", "import os; os.system('id')"],
                framework="python",
                language="Python",
                docker_image="python:3.11-slim",
            )
        )

    with pytest.raises(CommandPolicyError):
        validate_command(
            CommandSpec(
                executable="pytest",
                args=["tests;rm"],
                framework="pytest",
                language="Python",
                docker_image="python:3.11-slim",
            )
        )

    with pytest.raises(CommandPolicyError):
        validate_command(
            CommandSpec(
                executable="pytest",
                args=[],
                working_dir="../outside",
                framework="pytest",
                language="Python",
                docker_image="python:3.11-slim",
            )
        )


def test_valid_and_invalid_task_schema_and_path_traversal(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def process_payload(data):\n    return data\n", encoding="utf-8"
    )
    task_file = tmp_path / "tasks.json"
    task_file.write_text(json.dumps([_valid_task_dict()]), encoding="utf-8")

    ok_report = verify_repository(tmp_path, task_file=task_file, execute=False)
    assert ok_report.schema_valid is True
    assert ok_report.evidence_valid is True
    assert ok_report.verification_status == VerificationStatus.REQUIRES_HUMAN_REVIEW
    assert ok_report.task_results[0].resolved_symbols == ["process_payload"]

    bad_schema_file = tmp_path / "bad_schema.json"
    bad = _valid_task_dict()
    bad["title"] = "Too short"
    bad_schema_file.write_text(json.dumps([bad]), encoding="utf-8")
    bad_report = verify_repository(tmp_path, task_file=bad_schema_file, execute=False)
    assert bad_report.schema_valid is False
    assert bad_report.verification_status == VerificationStatus.FAILED

    traversal_file = tmp_path / "traversal.json"
    traversal_file.write_text(json.dumps([_valid_task_dict("../secret.py")]), encoding="utf-8")
    trav_report = verify_repository(tmp_path, task_file=traversal_file, execute=False)
    assert trav_report.evidence_valid is False
    assert trav_report.verification_status == VerificationStatus.FAILED

    dup_file = tmp_path / "duplicates.json"
    first_task = _valid_task_dict()
    second_task = {**_valid_task_dict(), "task_id": "RF-VAL002"}
    dup_file.write_text(json.dumps([first_task, second_task]), encoding="utf-8")
    dup_report = verify_repository(tmp_path, task_file=dup_file, execute=False)
    assert dup_report.evidence_valid is False
    assert dup_report.verification_status == VerificationStatus.FAILED


def test_missing_repository_path_raises(tmp_path):
    with pytest.raises(ValueError, match="Invalid repository directory"):
        verify_repository(tmp_path / "missing")


def test_symlink_escape_is_rejected_in_verification_and_sandbox_copy(tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = '123'\n", encoding="utf-8")

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    link_path = repo / "src" / "escape.py"

    try:
        os.symlink(outside, link_path)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")

    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps([_valid_task_dict("src/escape.py")]), encoding="utf-8")

    report = verify_repository(repo, task_file=task_file, execute=False)
    assert report.evidence_valid is False
    assert report.verification_status == VerificationStatus.FAILED

    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(ValueError, match="escapes repository boundary"):
        _copy_repo_safely(repo, dest)


def test_test_discovery_across_languages(tmp_path):
    py_repo = tmp_path / "py"
    py_repo.mkdir()
    (py_repo / "requirements.txt").write_text("pytest>=8.0\n", encoding="utf-8")
    (py_repo / "app.py").write_text("def x(): return 1\n", encoding="utf-8")
    py_disc = discover_tests(py_repo)
    assert py_disc.status == TestDiscoveryStatus.FOUND
    assert "pytest" in py_disc.discovered_frameworks

    js_repo = tmp_path / "js"
    js_repo.mkdir()
    (js_repo / "index.js").write_text("export const a = 1;\n", encoding="utf-8")
    (js_repo / "package.json").write_text(
        json.dumps({"scripts": {"test": "Error: no test specified"}}),
        encoding="utf-8",
    )
    js_disc = discover_tests(js_repo)
    assert js_disc.status == TestDiscoveryStatus.NONE_FOUND

    cpp_repo = tmp_path / "cpp"
    cpp_repo.mkdir()
    (cpp_repo / "main.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    cpp_disc = discover_tests(cpp_repo)
    assert cpp_disc.status == TestDiscoveryStatus.UNSUPPORTED


def test_docker_unavailable_skips_execution_without_host_fallback():
    report = verify_repository(
        "benchmarks/fixtures/python_service",
        execute=True,
        sandbox_provider=FakeSandboxProvider(available=False),
    )
    assert report.sandbox_status == SandboxStatus.UNAVAILABLE
    assert report.execution_status == StageStatus.SKIPPED
    assert report.behavioral_verification_status == BehavioralStatus.NOT_EXECUTED
    assert report.verification_status == VerificationStatus.SKIPPED
    assert report.executed_commands == []
    assert any("Docker sandbox is unavailable" in w for w in report.warnings)


def test_sandbox_timeout_nonzero_exit_missing_deps_and_oversized_output(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("pytest\nfastapi\n", encoding="utf-8")
    (repo / "app.py").write_text("def f(): return 1\n", encoding="utf-8")

    cmd = CommandSpec(
        executable="python",
        args=["-m", "pytest", "-q"],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )

    provider = DockerSandboxProvider()
    monkeypatch.setattr(provider, "is_available", lambda: True)

    created_temp_dirs: list[Path] = []
    real_tempdir = __import__("tempfile").TemporaryDirectory

    class TrackingTempDir(real_tempdir):
        def __enter__(self):
            p = super().__enter__()
            created_temp_dirs.append(Path(p))
            return p

    monkeypatch.setattr(
        "repoforge.verification.sandbox.tempfile.TemporaryDirectory", TrackingTempDir
    )

    # 1. Timeout handling + cleanup
    def fake_timeout(*args, **kwargs):
        if args[0][:2] == ["docker", "run"]:
            raise subprocess.TimeoutExpired(cmd="docker run", timeout=5, output=b"partial")
        return subprocess.CompletedProcess(args[0], 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_timeout)
    timeout_res = provider.execute(repo, cmd, timeout_seconds=5)
    assert timeout_res.execution_status == StageStatus.FAILED
    assert timeout_res.timed_out is True
    assert all(not d.exists() for d in created_temp_dirs)

    # 2. Missing dependencies
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "ModuleNotFoundError: No module named 'fastapi'"
        ),
    )
    dep_res = provider.execute(repo, cmd)
    assert dep_res.execution_status == StageStatus.SKIPPED
    assert dep_res.missing_dependencies is True

    # 3. Nonzero exit + oversized output + secret redaction
    huge_out = ("A" * (MAX_OUTPUT_CHARS + 500)) + "\napi_key=supersecretvalue123"
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, huge_out, ""),
    )
    fail_res = provider.execute(repo, cmd)
    assert fail_res.execution_status == StageStatus.FAILED
    assert fail_res.exit_code == 1
    assert fail_res.output_truncated is True
    assert "supersecretvalue123" not in fail_res.stdout_summary


def test_verification_reporting_and_cli_verify(tmp_path):
    out_dir = tmp_path / "verify_out"
    report = verify_repository(
        "benchmarks/fixtures/python_service",
        execute=True,
        sandbox_provider=FakeSandboxProvider(available=True),
    )
    assert report.verification_status == VerificationStatus.PASSED
    assert report.behavioral_verification_status == BehavioralStatus.BASELINE_TESTS_PASSED

    files = export_verification_reports(report, out_dir)
    assert Path(files["json"]).exists()
    assert Path(files["markdown"]).exists()
    md = Path(files["markdown"]).read_text(encoding="utf-8")
    assert "# RepoForge AI — Independent Verification Report" in md
    assert "baseline_tests_passed" in md

    cli_out = tmp_path / "cli_out"
    args = argparse.Namespace(
        repo="benchmarks/fixtures/python_service",
        task_file=None,
        output=str(cli_out),
        timeout=30,
        no_execute=True,
    )
    exit_code = cli.verify_command(args)
    assert exit_code == 2
    assert (cli_out / "verification_report.json").exists()
    assert (cli_out / "verification_report.md").exists()


@pytest.mark.skipif(
    not DockerSandboxProvider().is_available(),
    reason="Docker daemon is not available in this environment",
)
def test_optional_docker_integration_on_python_fixture():
    report = verify_repository("benchmarks/fixtures/python_service", execute=True)
    assert report.sandbox_status == SandboxStatus.AVAILABLE


def test_sandbox_distinguishes_external_and_internal_missing_modules(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["pydantic>=2.0"]\n',
        encoding="utf-8",
    )
    (repo / "app.py").write_text("def ok(): return 1\n", encoding="utf-8")
    (repo / "localpkg").mkdir()
    (repo / "localpkg" / "__init__.py").write_text("", encoding="utf-8")

    py_cmd = CommandSpec(
        executable="python",
        args=["-m", "pytest", "-q"],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    js_cmd = CommandSpec(
        executable="npm",
        args=["test"],
        framework="jest",
        language="JavaScript",
        docker_image="node:20-slim",
    )

    provider = DockerSandboxProvider()
    monkeypatch.setattr(provider, "is_available", lambda: True)

    # 1. Missing external pytest runner -> SKIPPED
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "No module named 'pytest'"),
    )
    res_pytest = provider.execute(repo, py_cmd)
    assert res_pytest.execution_status == StageStatus.SKIPPED
    assert res_pytest.missing_dependencies is True

    # 2. Missing declared external package -> SKIPPED
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "ModuleNotFoundError: No module named 'pydantic'"
        ),
    )
    res_pydantic = provider.execute(repo, py_cmd)
    assert res_pydantic.execution_status == StageStatus.SKIPPED
    assert res_pydantic.missing_dependencies is True

    # 3. Missing repository-internal module (app.bad_module, localpkg.missing) -> FAILED
    for internal_mod in ("app.bad_module", "localpkg.missing"):
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *a, m=internal_mod, **kw: subprocess.CompletedProcess(
                a[0], 1, "", f"ModuleNotFoundError: No module named '{m}'"
            ),
        )
        res_internal = provider.execute(repo, py_cmd)
        assert res_internal.execution_status == StageStatus.FAILED
        assert res_internal.missing_dependencies is False
        assert internal_mod in res_internal.stderr_summary

    # 4. Undeclared/uncertain Python module -> FAILED
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "ModuleNotFoundError: No module named 'hallucinated_pkg'"
        ),
    )
    res_uncertain = provider.execute(repo, py_cmd)
    assert res_uncertain.execution_status == StageStatus.FAILED
    assert res_uncertain.missing_dependencies is False

    # 5. JS relative import vs external runner -> FAILED vs SKIPPED
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "Error: Cannot find module './missing_helper'"
        ),
    )
    res_js_internal = provider.execute(repo, js_cmd)
    assert res_js_internal.execution_status == StageStatus.FAILED
    assert res_js_internal.missing_dependencies is False

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "Error: Cannot find module 'jest'"
        ),
    )
    res_js_runner = provider.execute(repo, js_cmd)
    assert res_js_runner.execution_status == StageStatus.SKIPPED
    assert res_js_runner.missing_dependencies is True

    # 6. Other external offline dependency pattern -> SKIPPED
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "Cannot resolve plugin: repository is offline"
        ),
    )
    res_offline = provider.execute(repo, py_cmd)
    assert res_offline.execution_status == StageStatus.SKIPPED
    assert res_offline.missing_dependencies is True


def _make_python_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "app.py").write_text(
        "def process_payload(x):\n    return x\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_app.py").write_text(
        "def test_ok():\n    assert True\n",
        encoding="utf-8",
    )
    return repo


def _py_cmd(args: list[str] | None = None, framework: str = "pytest") -> CommandSpec:
    return CommandSpec(
        executable="python",
        args=args or ["-m", "pytest", "-q"],
        framework=framework,
        language="Python",
        docker_image="python:3.11-slim",
    )


def test_verify_repository_failed_and_timeout_sandbox_results(tmp_path):
    repo = _make_python_repo(tmp_path)
    cmd = _py_cmd()

    failed_provider = FakeSandboxProvider(
        available=True,
        result=ExecutionResult(
            command=cmd,
            execution_status=StageStatus.FAILED,
            exit_code=1,
            duration_seconds=0.1,
            failure_details=["1 failed"],
        ),
    )
    failed_report = verify_repository(repo, sandbox_provider=failed_provider)
    assert failed_report.execution_status == StageStatus.FAILED
    assert failed_report.behavioral_verification_status == BehavioralStatus.BASELINE_TESTS_FAILED
    assert failed_report.verification_status == VerificationStatus.FAILED
    assert failed_report.exit_code == 1

    timeout_provider = FakeSandboxProvider(
        available=True,
        result=ExecutionResult(
            command=cmd,
            execution_status=StageStatus.FAILED,
            exit_code=None,
            timed_out=True,
            duration_seconds=60.0,
            failure_details=["Command timed out"],
        ),
    )
    timeout_report = verify_repository(repo, sandbox_provider=timeout_provider)
    assert timeout_report.execution_status == StageStatus.FAILED
    assert timeout_report.behavioral_verification_status == BehavioralStatus.BASELINE_TESTS_FAILED
    assert timeout_report.verification_status == VerificationStatus.FAILED
    assert timeout_report.exit_code is None


@pytest.mark.parametrize(
    ("stage_status", "expected_verification_status"),
    [
        (StageStatus.ERROR, VerificationStatus.ERROR),
        (StageStatus.BLOCKED, VerificationStatus.BLOCKED),
        (StageStatus.UNSUPPORTED, VerificationStatus.SKIPPED),
    ],
)
def test_verify_repository_non_passing_sandbox_statuses_never_promoted(
    tmp_path, stage_status, expected_verification_status
):
    repo = _make_python_repo(tmp_path, name=f"repo_{stage_status.value}")
    cmd = _py_cmd()
    provider = FakeSandboxProvider(
        available=True,
        result=ExecutionResult(
            command=cmd,
            execution_status=stage_status,
            exit_code=None,
            duration_seconds=0.05,
        ),
    )
    report = verify_repository(repo, sandbox_provider=provider)
    assert report.execution_status == stage_status
    assert report.verification_status == expected_verification_status
    assert report.verification_status != VerificationStatus.PASSED


def test_verify_repository_empty_execution_results_when_found_never_passed(tmp_path, monkeypatch):
    repo = _make_python_repo(tmp_path, name="repo_empty_exec")
    monkeypatch.setattr(
        "repoforge.verification.verification_runner.discover_tests",
        lambda _root: DiscoveryResult(
            status=TestDiscoveryStatus.FOUND,
            discovered_frameworks=["pytest"],
            approved_commands=[],
        ),
    )
    report = verify_repository(repo, sandbox_provider=FakeSandboxProvider(available=True))
    assert report.test_discovery_status == TestDiscoveryStatus.FOUND
    assert report.execution_results == []
    assert report.execution_status == StageStatus.SKIPPED
    assert report.behavioral_verification_status == BehavioralStatus.NOT_EXECUTED
    assert report.verification_status == VerificationStatus.SKIPPED
    assert report.verification_status != VerificationStatus.PASSED


def test_verify_repository_discovery_error_sets_error_statuses(tmp_path, monkeypatch):
    repo = _make_python_repo(tmp_path, name="repo_disc_err")
    monkeypatch.setattr(
        "repoforge.verification.verification_runner.discover_tests",
        lambda _root: DiscoveryResult(
            status=TestDiscoveryStatus.ERROR,
            warnings=["Failed to inspect repository tests."],
        ),
    )
    report = verify_repository(repo, sandbox_provider=FakeSandboxProvider(available=True))
    assert report.test_discovery_status == TestDiscoveryStatus.ERROR
    assert report.execution_status == StageStatus.ERROR
    assert report.verification_status == VerificationStatus.ERROR


def test_verify_repository_multi_command_exit_code_aggregation(tmp_path, monkeypatch):
    repo = _make_python_repo(tmp_path, name="repo_multi_cmd")
    cmd1 = _py_cmd(["-m", "pytest", "-q"], framework="pytest")
    cmd2 = _py_cmd(["-m", "unittest"], framework="unittest")

    monkeypatch.setattr(
        "repoforge.verification.verification_runner.discover_tests",
        lambda _root: DiscoveryResult(
            status=TestDiscoveryStatus.FOUND,
            discovered_frameworks=["pytest", "unittest"],
            approved_commands=[cmd1, cmd2],
        ),
    )

    class _SequenceSandboxProvider(SandboxProvider):
        def __init__(self, results: list[ExecutionResult]):
            self._results = iter(results)

        def is_available(self) -> bool:
            return True

        def execute(
            self,
            repository_path: Path,
            command: CommandSpec,
            timeout_seconds: int = 60,
        ) -> ExecutionResult:
            return next(self._results)

    # First command fails with exit_code=2, second passes with exit_code=0 -> exit_code == 2
    fail_then_pass = _SequenceSandboxProvider(
        [
            ExecutionResult(
                command=cmd1,
                execution_status=StageStatus.FAILED,
                exit_code=2,
                duration_seconds=0.1,
            ),
            ExecutionResult(
                command=cmd2,
                execution_status=StageStatus.PASSED,
                exit_code=0,
                duration_seconds=0.1,
            ),
        ]
    )
    report_fail = verify_repository(repo, sandbox_provider=fail_then_pass)
    assert report_fail.execution_status == StageStatus.FAILED
    assert report_fail.exit_code == 2

    # First command times out (exit_code=None), second passes (exit_code=0) -> exit_code is None
    timeout_then_pass = _SequenceSandboxProvider(
        [
            ExecutionResult(
                command=cmd1,
                execution_status=StageStatus.FAILED,
                exit_code=None,
                timed_out=True,
                duration_seconds=60.0,
            ),
            ExecutionResult(
                command=cmd2,
                execution_status=StageStatus.PASSED,
                exit_code=0,
                duration_seconds=0.1,
            ),
        ]
    )
    report_timeout = verify_repository(repo, sandbox_provider=timeout_then_pass)
    assert report_timeout.execution_status == StageStatus.FAILED
    assert report_timeout.exit_code is None


def test_verify_repository_unresolved_evidence_fails_even_when_tests_pass(tmp_path):
    repo = _make_python_repo(tmp_path, name="repo_bad_evidence")
    task = _valid_task_dict()
    task["evidence"] = {"target_symbol": "nonexistent_symbol"}
    task_file = tmp_path / "task_bad_evidence.json"
    task_file.write_text(json.dumps(task), encoding="utf-8")

    report = verify_repository(
        repo,
        task_file=task_file,
        sandbox_provider=FakeSandboxProvider(available=True),
    )
    assert report.schema_valid is True
    assert report.evidence_valid is False
    assert report.execution_status == StageStatus.PASSED
    assert report.verification_status == VerificationStatus.FAILED


def test_resolve_task_symbols_and_verify_repository_resolve_methods_and_nested_functions(tmp_path):
    code_analysis = [
        {
            "path": "src/app.py",
            "functions": [{"name": "outer", "nested_functions": ["inner_helper"]}],
            "classes": [
                {
                    "name": "OrderService",
                    "methods": ["create_order"],
                    "method_details": [
                        {"name": "cancel_order", "nested_functions": ["inner_cleanup"]}
                    ],
                }
            ],
        }
    ]

    for symbol in ("create_order", "cancel_order", "inner_helper", "inner_cleanup"):
        status, resolved, unresolved = _resolve_task_symbols(
            {"relevant_files": ["src/app.py"], "evidence": {"target_symbol": symbol}},
            code_analysis,
        )
        assert status == StageStatus.PASSED
        assert resolved == [symbol]
        assert unresolved == []

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(
        "def outer():\n"
        "    def inner_helper():\n"
        "        return 1\n"
        "    return inner_helper()\n\n"
        "class OrderService:\n"
        "    def create_order(self):\n"
        "        def inner_cleanup():\n"
        "            return 2\n"
        "        return inner_cleanup()\n",
        encoding="utf-8",
    )
    method_task = _valid_task_dict()
    method_task["evidence"] = {"target_symbol": "create_order"}
    nested_task = {
        "task_id": "RF-VAL002",
        "title": "Harden inner_cleanup nested helper behavior",
        "description": (
            "Inspect nested helper `inner_cleanup` inside `src/app.py` and ensure "
            "it returns a deterministic cleanup status."
        ),
        "difficulty": "easy",
        "relevant_files": ["src/app.py"],
        "requirements": [
            "Ensure `inner_cleanup` in `src/app.py` handles empty state cleanly.",
            "Preserve `OrderService.create_order` return value.",
        ],
        "acceptance_criteria": [
            {"description": "Calling `create_order` returns the expected cleanup integer."},
            {"description": "`inner_cleanup` executes without raising unexpected errors."},
        ],
        "test_scenarios": [
            "Call `OrderService().create_order()` and assert it returns 2.",
            "Invoke cleanup path twice and verify deterministic output.",
        ],
        "evidence": {"target_symbol": "inner_cleanup"},
    }
    task_file = tmp_path / "tasks.json"
    task_file.write_text(json.dumps([method_task, nested_task]), encoding="utf-8")

    report = verify_repository(tmp_path, task_file=task_file, execute=False)

    assert report.schema_valid is True
    assert report.evidence_valid is True
    assert report.task_results[0].resolved_symbols == ["create_order"]
    assert report.task_results[1].resolved_symbols == ["inner_cleanup"]


@pytest.mark.parametrize(
    "docker_image",
    [
        "--privileged",
        "",
        "   ",
        "python:3.11 --rm",
        "python:3.11\x00",
        "../evil:latest",
        "reg//img",
    ],
)
def test_validate_command_and_sandbox_reject_invalid_docker_image_before_subprocess(
    tmp_path: Path, docker_image: str, monkeypatch: pytest.MonkeyPatch
):
    spec = CommandSpec(
        executable="pytest",
        args=[],
        framework="pytest",
        language="Python",
        docker_image=docker_image,
    )

    def unexpected_subprocess(*args, **kwargs):
        pytest.fail("subprocess.run must not be called for invalid docker_image")

    monkeypatch.setattr(subprocess, "run", unexpected_subprocess)

    with pytest.raises(CommandPolicyError):
        validate_command(spec)

    provider = DockerSandboxProvider()
    with pytest.raises(CommandPolicyError):
        provider.execute(tmp_path, spec)


@pytest.mark.parametrize("timeout_seconds", [0, -1, True, float("nan"), float("inf")])
def test_docker_sandbox_rejects_invalid_timeout_seconds(
    tmp_path: Path, timeout_seconds, monkeypatch: pytest.MonkeyPatch
):
    spec = CommandSpec(
        executable="pytest",
        args=[],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )

    def unexpected_subprocess(*args, **kwargs):
        pytest.fail("subprocess.run must not be called for invalid timeout_seconds")

    monkeypatch.setattr(subprocess, "run", unexpected_subprocess)

    provider = DockerSandboxProvider()
    with pytest.raises(ValueError, match="timeout_seconds"):
        provider.execute(tmp_path, spec, timeout_seconds=timeout_seconds)


@pytest.mark.parametrize(
    "exc",
    [
        OSError("docker daemon unreachable"),
        subprocess.SubprocessError("unexpected docker failure"),
    ],
)
def test_docker_sandbox_run_oserror_or_subprocess_error_returns_failed_without_host_fallback(
    tmp_path: Path, exc: BaseException, monkeypatch: pytest.MonkeyPatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    spec = CommandSpec(
        executable="pytest",
        args=[],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    provider = DockerSandboxProvider()
    monkeypatch.setattr(provider, "is_available", lambda: True)

    calls: list[list[str]] = []

    def fail_docker_run(cmd, **kwargs):
        calls.append(cmd)
        raise exc

    monkeypatch.setattr(subprocess, "run", fail_docker_run)
    result = provider.execute(repo, spec, timeout_seconds=10)

    assert result.execution_status == StageStatus.FAILED
    assert result.exit_code is None
    assert result.timed_out is False
    assert any("Sandbox execution failed" in d for d in result.failure_details)
    assert len(calls) == 1
    assert calls[0][:2] == ["docker", "run"]


@pytest.mark.parametrize(
    "rm_exc",
    [
        subprocess.TimeoutExpired(cmd=["docker", "rm"], timeout=5),
        OSError("docker rm failed"),
    ],
)
def test_docker_sandbox_timeout_with_rm_failure_still_returns_timed_out_result(
    tmp_path: Path, rm_exc: BaseException, monkeypatch: pytest.MonkeyPatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    spec = CommandSpec(
        executable="pytest",
        args=[],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    provider = DockerSandboxProvider()
    monkeypatch.setattr(provider, "is_available", lambda: True)

    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["docker", "run"]:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=5, output=b"partial", stderr=b"err")
        if cmd[:3] == ["docker", "rm", "-f"]:
            raise rm_exc
        pytest.fail(f"Unexpected command: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = provider.execute(repo, spec, timeout_seconds=5)

    assert result.execution_status == StageStatus.FAILED
    assert result.timed_out is True
    assert result.exit_code is None
    assert result.stdout_summary == "partial"
    assert result.stderr_summary == "err"
    assert any("timed out" in d for d in result.failure_details)
    assert len(calls) == 2
    assert calls[1][:3] == ["docker", "rm", "-f"]


def test_docker_sandbox_is_available_failure_modes(monkeypatch: pytest.MonkeyPatch):
    import shutil

    provider = DockerSandboxProvider()

    # 1. Missing docker binary
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: pytest.fail("subprocess.run must not run when docker is missing"),
    )
    assert provider.is_available() is False

    # 2. Nonzero docker info
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/docker")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "daemon down"),
    )
    assert provider.is_available() is False

    # 3. TimeoutExpired
    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=["docker", "info"], timeout=5)

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    assert provider.is_available() is False

    # 4. OSError
    def raise_oserror(*args, **kwargs):
        raise OSError("cannot execute docker")

    monkeypatch.setattr(subprocess, "run", raise_oserror)
    assert provider.is_available() is False


def test_docker_sandbox_execute_enforces_isolation_flags_and_minimal_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    spec = CommandSpec(
        executable="python",
        args=["-m", "pytest", "-q"],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    provider = DockerSandboxProvider()
    monkeypatch.setattr(provider, "is_available", lambda: True)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-must-not-leak")

    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(cmd, 0, "1 passed", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = provider.execute(repo, spec, timeout_seconds=30)

    assert result.execution_status == StageStatus.PASSED
    docker_cmd: list[str] = captured["cmd"]

    # Verify required isolation flags
    assert "--read-only" in docker_cmd
    for flag, val in [
        ("--network", "none"),
        ("--cap-drop", "ALL"),
        ("--security-opt", "no-new-privileges"),
        ("--user", "65534:65534"),
    ]:
        idx = docker_cmd.index(flag)
        assert docker_cmd[idx + 1] == val

    mount_idx = docker_cmd.index("-v")
    assert docker_cmd[mount_idx + 1].endswith(":/workspace:ro")

    # Verify minimal environment (only PATH, no leaked host secrets)
    assert captured["env"] == {"PATH": os.environ.get("PATH", "")}
    assert "OPENAI_API_KEY" not in captured["env"]


# ---------------------------------------------------------------------------
# M13.3 Regression tests — exit code aggregation for non-FAILED statuses
# ---------------------------------------------------------------------------


def _make_exec_result(
    status: StageStatus,
    exit_code: int | None,
    framework: str = "pytest",
) -> ExecutionResult:
    return ExecutionResult(
        command=CommandSpec(
            executable="pytest",
            args=[],
            framework=framework,
            language="Python",
            docker_image="python:3.11-slim",
        ),
        execution_status=status,
        exit_code=exit_code,
    )


def _make_blocked_result(exit_code: int | None = 137) -> ExecutionResult:
    return _make_exec_result(StageStatus.BLOCKED, exit_code)


def _make_error_result(exit_code: int | None = 2) -> ExecutionResult:
    return _make_exec_result(StageStatus.ERROR, exit_code)


def _make_skipped_result(exit_code: int | None = None) -> ExecutionResult:
    return _make_exec_result(StageStatus.SKIPPED, exit_code)


class _SequenceSandboxProvider(SandboxProvider):
    def __init__(self, results: list[ExecutionResult]):
        self._results = list(results)
        self._index = 0

    def is_available(self) -> bool:
        return True

    def execute(
        self,
        repository_path: Path,
        command: CommandSpec,
        timeout_seconds: int = 60,
    ) -> ExecutionResult:
        result = self._results[self._index]
        self._index += 1
        return result


def _run_verify_with_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    results: list[ExecutionResult],
):
    from repoforge.verification import verification_runner as vr

    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    commands = [r.command for r in results]
    discovery = DiscoveryResult(
        status=TestDiscoveryStatus.FOUND,
        discovered_frameworks=[c.framework for c in commands],
        approved_commands=commands,
    )
    monkeypatch.setattr(vr, "discover_tests", lambda _root: discovery)
    return verify_repository(
        repo,
        execute=True,
        sandbox_provider=_SequenceSandboxProvider(results),
    )


def test_exit_code_first_blocked_result_used_not_last(tmp_path, monkeypatch):
    """For BLOCKED aggregate status, exit_code of the first blocked result is used."""
    report = _run_verify_with_results(
        tmp_path,
        monkeypatch,
        [
            _make_blocked_result(exit_code=137),
            _make_exec_result(StageStatus.PASSED, exit_code=0, framework="unittest"),
        ],
    )
    assert report.execution_status == StageStatus.BLOCKED
    assert report.verification_status == VerificationStatus.BLOCKED
    assert report.exit_code == 137


def test_exit_code_first_error_result_used_not_last(tmp_path, monkeypatch):
    """For ERROR aggregate status, exit_code of the first error result is used."""
    report = _run_verify_with_results(
        tmp_path,
        monkeypatch,
        [
            _make_error_result(exit_code=2),
            _make_blocked_result(exit_code=99),
        ],
    )
    assert report.execution_status == StageStatus.ERROR
    assert report.verification_status == VerificationStatus.ERROR
    assert report.exit_code == 2


def test_exit_code_none_preserved_for_timed_out_blocked_result(tmp_path, monkeypatch):
    """When first BLOCKED result has exit_code=None (timeout), None is propagated."""
    report = _run_verify_with_results(
        tmp_path,
        monkeypatch,
        [
            _make_blocked_result(exit_code=None),
            _make_exec_result(StageStatus.PASSED, exit_code=0, framework="unittest"),
        ],
    )
    assert report.execution_status == StageStatus.BLOCKED
    assert report.exit_code is None


def test_exit_code_none_preserved_for_timed_out_error_result(tmp_path, monkeypatch):
    """When first ERROR result has exit_code=None, None is propagated."""
    report = _run_verify_with_results(
        tmp_path,
        monkeypatch,
        [
            _make_error_result(exit_code=None),
            _make_error_result(exit_code=2),
        ],
    )
    assert report.execution_status == StageStatus.ERROR
    assert report.exit_code is None


def test_exit_code_passed_aggregate_uses_last_result(tmp_path, monkeypatch):
    """PASSED aggregate exit code still uses the last result (backward compat)."""
    report = _run_verify_with_results(
        tmp_path,
        monkeypatch,
        [
            _make_exec_result(StageStatus.PASSED, 0),
            _make_exec_result(StageStatus.PASSED, 0, framework="unittest"),
        ],
    )
    assert report.execution_status == StageStatus.PASSED
    assert report.exit_code == 0


# ---------------------------------------------------------------------------
# M13.3 Security Remediation regression tests
# ---------------------------------------------------------------------------


def test_verification_exporters_reject_symlinks_in_dirs_parents_and_files(tmp_path, monkeypatch):
    """H-1: Reject symlinked dir, parent ancestor, and target .json/.md verification files."""
    from repoforge.verification.models import VerificationReport
    from repoforge.verification.reporting import (
        export_verification_json,
        export_verification_markdown,
        export_verification_reports,
    )

    report = VerificationReport(
        verification_id="verify-sym",
        repository_identifier="repo",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        verification_status=VerificationStatus.PASSED,
        test_discovery_status=TestDiscoveryStatus.FOUND,
        sandbox_status=SandboxStatus.AVAILABLE,
        execution_status=StageStatus.PASSED,
        behavioral_verification_status=BehavioralStatus.BASELINE_TESTS_PASSED,
        requires_human_review=True,
    )

    sym_dir = tmp_path / "sym_dir"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_verification_json(report, sym_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_verification_markdown(report, sym_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_verification_reports(report, sym_dir)

    sym_parent = tmp_path / "sym_parent"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_parent)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_verification_reports(report, sym_parent / "nested" / "verify.json")

    out_dir = tmp_path / "out_dir"
    out_dir.mkdir()
    custom_json = out_dir / "verify.json"
    custom_md = out_dir / "verify.md"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == custom_md)
    with pytest.raises(ValueError, match="symlinked output file"):
        export_verification_reports(report, custom_json)
    assert not custom_json.exists()


def test_verification_markdown_sanitizes_diagnostics_while_json_stays_verbatim(tmp_path):
    """M-2/M-3: Verification Markdown sanitizes secrets/paths/HTML/headings; JSON stays raw."""
    from repoforge.verification.models import TaskVerificationResult, VerificationReport
    from repoforge.verification.reporting import export_verification_reports

    raw_detail = (
        r"Error in C:\Users\dev\AppData\Local\Temp\repoforge_agent_1\workspace\app.py "
        "with OPENAI_API_KEY=sk-verify-123\n# Injected Heading"
    )
    report = VerificationReport(
        verification_id="verify-sec",
        repository_identifier="repo",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        verification_status=VerificationStatus.FAILED,
        test_discovery_status=TestDiscoveryStatus.FOUND,
        sandbox_status=SandboxStatus.AVAILABLE,
        execution_status=StageStatus.FAILED,
        behavioral_verification_status=BehavioralStatus.BASELINE_TESTS_FAILED,
        task_results=[
            TaskVerificationResult(
                task_id="RF-V1",
                title="Title <script>alert(1)</script>",
                schema_valid=False,
                evidence_valid=False,
                symbol_resolution_status=StageStatus.FAILED,
                errors=["Task error GITHUB_TOKEN=ghp_vtok123"],
            )
        ],
        failure_details=[raw_detail],
        warnings=["Warn <img src=x> Authorization: Basic dXNlcjpwYXNz"],
        requires_human_review=True,
    )

    files = export_verification_reports(report, tmp_path / "verify_out")
    json_data = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    md_text = Path(files["markdown"]).read_text(encoding="utf-8")

    assert json_data["failure_details"] == [raw_detail]
    assert json_data["task_results"][0]["title"] == "Title <script>alert(1)</script>"

    assert "repoforge_agent_" not in md_text
    assert "sk-verify-123" not in md_text
    assert "ghp_vtok123" not in md_text
    assert "dXNlcjpwYXNz" not in md_text
    assert "<script>" not in md_text
    assert "<img src=x>" not in md_text
    assert "\n# Injected Heading" not in md_text
    assert "&lt;script&gt;" in md_text


def test_verification_and_sandbox_copy_reject_external_and_nested_ntfs_junctions(tmp_path):
    import os

    if os.name != "nt":
        pytest.skip("NTFS junctions are Windows-specific")

    import _winapi

    from repoforge.verification.sandbox import _copy_repo_safely
    from repoforge.verification.verification_runner import _check_symlink_escape

    outside = tmp_path / "outside_secret"
    outside.mkdir()
    (outside / "secret.py").write_text("SECRET = 1\n", encoding="utf-8")

    repo = tmp_path / "repo"
    (repo / "nested" / "sub").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def process_payload():\n    return 1\n", encoding="utf-8")

    junction = repo / "nested" / "sub" / "escape"
    try:
        _winapi.CreateJunction(str(outside), str(junction))
    except OSError as exc:
        pytest.skip(f"NTFS junction creation unavailable: {exc}")

    try:
        errors = _check_symlink_escape(
            ["nested/sub/escape/secret.py", "src/app.py"],
            repo.resolve(),
        )
        assert any("escapes repository boundary" in err for err in errors)
        assert not any("src/app.py" in err for err in errors)

        dest = tmp_path / "sandbox_dest"
        with pytest.raises(ValueError, match="escapes repository boundary"):
            _copy_repo_safely(repo, dest)
    finally:
        if junction.exists():
            os.rmdir(junction)


def test_copy_repo_safely_skips_case_variant_ignored_dirs_on_windows_and_keeps_normal_files(
    tmp_path, monkeypatch
):
    from repoforge.intelligence import file_discovery
    from repoforge.verification.sandbox import _copy_repo_safely

    monkeypatch.setattr(file_discovery, "_is_windows_platform", lambda: True)

    repo = tmp_path / "repo"
    (repo / ".GIT").mkdir(parents=True)
    (repo / ".GIT" / "config").write_text("[core]\n", encoding="utf-8")
    (repo / ".Venv").mkdir()
    (repo / ".Venv" / "pyvenv.cfg").write_text("home=x\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")

    dest = tmp_path / "dest"
    _copy_repo_safely(repo, dest)

    assert (dest / "src" / "app.py").is_file()
    assert not (dest / ".GIT").exists()
    assert not (dest / ".Venv").exists()


def test_load_tasks_from_file_prefers_verified_tasks_and_falls_back(tmp_path):
    """CSI-02: _load_tasks_from_file prefers non-empty generation.verified_tasks."""
    from repoforge.verification.verification_runner import _load_tasks_from_file

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("def process_payload():\n    return 1\n", encoding="utf-8")

    valid_task = _valid_task_dict("src/app.py")
    rejected_task = {**_valid_task_dict("src/missing.py"), "task_id": "RF-REJECTED"}

    report_with_verified = tmp_path / "tasks_with_verified.json"
    report_with_verified.write_text(
        json.dumps(
            {
                "generation": {
                    "tasks": [valid_task, rejected_task],
                    "verified_tasks": [valid_task],
                }
            }
        ),
        encoding="utf-8",
    )
    selected = _load_tasks_from_file(report_with_verified)
    assert [t["task_id"] for t in selected] == [valid_task["task_id"]]

    verify_report = verify_repository(repo, task_file=report_with_verified, execute=False)
    assert verify_report.evidence_valid is True
    assert [tr.task_id for tr in verify_report.task_results] == [valid_task["task_id"]]

    # Fallback to generation.tasks when verified_tasks is absent or empty.
    for extra_gen in ({}, {"verified_tasks": []}):
        fallback_file = tmp_path / "tasks_fallback.json"
        fallback_file.write_text(
            json.dumps({"generation": {"tasks": [valid_task], **extra_gen}}),
            encoding="utf-8",
        )
        fallback = _load_tasks_from_file(fallback_file)
        assert [t["task_id"] for t in fallback] == [valid_task["task_id"]]


def test_sandbox_detects_unquoted_python_module_and_shell_runner_missing(tmp_path, monkeypatch):
    """M13.4.4: Unquoted `python -m` and shell `not found` runner errors skip cleanly."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def ok(): return 1\n", encoding="utf-8")

    py_cmd = CommandSpec(
        executable="python",
        args=["-m", "pytest", "-q"],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    js_cmd = CommandSpec(
        executable="npm",
        args=["test"],
        framework="npm test",
        language="JavaScript/TypeScript",
        docker_image="node:20-slim",
    )

    provider = DockerSandboxProvider()
    monkeypatch.setattr(provider, "is_available", lambda: True)

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, "", "/usr/local/bin/python: No module named pytest\n"
        ),
    )
    py_res = provider.execute(repo, py_cmd)
    assert py_res.execution_status == StageStatus.SKIPPED
    assert py_res.missing_dependencies is True

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 127, "", "sh: 1: jest: not found\n"),
    )
    js_res = provider.execute(repo, js_cmd)
    assert js_res.execution_status == StageStatus.SKIPPED
    assert js_res.missing_dependencies is True


@pytest.mark.parametrize("exit_code", [125, 126])
def test_sandbox_classifies_docker_infra_exit_codes_as_error_not_test_failure(
    tmp_path, exit_code: int, monkeypatch: pytest.MonkeyPatch
):
    """M13.4.4: Docker exit codes 125/126 are ERROR/NOT_EXECUTED, never BASELINE_TESTS_FAILED."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "test_app.py").write_text("import unittest\n", encoding="utf-8")

    class _InfraErrorSandbox(DockerSandboxProvider):
        def is_available(self) -> bool:
            return True

    provider = _InfraErrorSandbox()
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], exit_code, "", "docker: Error response from daemon: container runtime error"
        ),
    )
    report = verify_repository(repo, execute=True, sandbox_provider=provider)
    assert report.execution_status == StageStatus.ERROR
    assert report.behavioral_verification_status == BehavioralStatus.NOT_EXECUTED
    assert report.verification_status == VerificationStatus.ERROR
    assert report.exit_code == exit_code


def test_sandbox_removes_container_on_base_exception_interrupt(tmp_path, monkeypatch):
    """M13.4.4: Interrupting docker run (BaseException) still cleans up the named container."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    spec = CommandSpec(
        executable="pytest",
        args=[],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    provider = DockerSandboxProvider()
    monkeypatch.setattr(provider, "is_available", lambda: True)

    calls: list[list[str]] = []

    def interrupt_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["docker", "run"]:
            raise KeyboardInterrupt("simulated interrupt")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", interrupt_run)
    with pytest.raises(KeyboardInterrupt):
        provider.execute(repo, spec, timeout_seconds=10)

    assert len(calls) == 2
    assert calls[0][:2] == ["docker", "run"]
    assert calls[1][:3] == ["docker", "rm", "-f"]


def test_discover_tests_unittest_adapts_to_root_and_test_dir_layouts(tmp_path):
    """M13.4.4: unittest discovery adapts to `test/` and root `test_*.py` layouts."""
    root_repo = tmp_path / "root_repo"
    root_repo.mkdir()
    (root_repo / "test_basic.py").write_text("import unittest\n", encoding="utf-8")
    root_discovery = discover_tests(root_repo)
    assert root_discovery.approved_commands[0].args == ["-m", "unittest", "discover"]

    test_dir_repo = tmp_path / "test_dir_repo"
    (test_dir_repo / "test").mkdir(parents=True)
    (test_dir_repo / "test" / "test_basic.py").write_text("import unittest\n", encoding="utf-8")
    test_dir_discovery = discover_tests(test_dir_repo)
    assert test_dir_discovery.approved_commands[0].args == [
        "-m",
        "unittest",
        "discover",
        "-s",
        "test",
    ]


@pytest.mark.skipif(
    not DockerSandboxProvider().is_available(),
    reason="Docker daemon is not available in this environment",
)
def test_optional_docker_integration_unittest_passes_and_missing_pytest_skips(tmp_path):
    """M13.4.4: Real Docker passes stdlib unittest and skips missing pytest cleanly."""
    py_report = verify_repository("benchmarks/fixtures/python_service", execute=True)
    assert py_report.sandbox_status == SandboxStatus.AVAILABLE
    assert py_report.execution_status == StageStatus.SKIPPED
    assert py_report.behavioral_verification_status == BehavioralStatus.NOT_EXECUTED
    assert py_report.execution_results[0].missing_dependencies is True

    unittest_repo = tmp_path / "unittest_repo"
    unittest_repo.mkdir()
    (unittest_repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (unittest_repo / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\n\n"
        "class TestCalc(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(2, 3), 5)\n",
        encoding="utf-8",
    )
    unit_report = verify_repository(unittest_repo, execute=True)
    assert unit_report.sandbox_status == SandboxStatus.AVAILABLE
    assert unit_report.execution_status == StageStatus.PASSED
    assert unit_report.behavioral_verification_status == BehavioralStatus.BASELINE_TESTS_PASSED
    assert unit_report.verification_status == VerificationStatus.PASSED
    assert unit_report.exit_code == 0
