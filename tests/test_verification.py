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
from repoforge.verification.test_discovery import discover_tests
from repoforge.verification.verification_runner import verify_repository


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
    with pytest.raises(ValueError, match="Symlink escapes repository boundary"):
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
    (repo / "requirements.txt").write_text("pytest\n", encoding="utf-8")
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
