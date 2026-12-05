import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from repoforge.agents import AgentExecutionStatus, AgentInput, CodexAdapter, build_prompt
from repoforge.agents.codex import _redact
from repoforge.task_generation.schemas import CodingTask


def _input(workspace: Path) -> AgentInput:
    task = CodingTask(
        task_id="RF-CODEX-001",
        title="Improve payload validation",
        description="Validate incoming payloads before the service processes them.",
        difficulty="medium",
        relevant_files=["src/app.py"],
        requirements=["Reject empty payloads."],
        acceptance_criteria=[
            {"description": "Empty payloads raise a validation error."},
            {"description": "Valid payloads continue through processing."},
        ],
        test_scenarios=["Submit an empty payload.", "Submit a valid payload."],
    )
    return AgentInput(task=task, workspace_path=workspace, run_id="test-run")


class _Process:
    def __init__(self, returncode=0, stdout=b'{"type":"turn.completed"}\n', stderr=b""):
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self.killed = asyncio.Event()

    async def communicate(self):
        return self._stdout, self._stderr

    def kill(self):
        self.killed.set()
        self.returncode = -9

    async def wait(self):
        return self.returncode


def _git_subcommand(args: tuple[object, ...]) -> str | None:
    idx = 1
    while idx < len(args):
        if args[idx] == "-c":
            idx += 2
            continue
        return str(args[idx])
    return None


def _mock_exec(monkeypatch, result=None, *, missing=False):
    calls = []

    async def fake_exec(*args, **kwargs):
        calls.append((args, kwargs))
        if args[0] == "git":
            subcmd = _git_subcommand(args)
            if subcmd == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            if subcmd == "ls-files":
                untracked = Path(kwargs["cwd"]) / "new.txt"
                return _Process(stdout=b"new.txt\0" if untracked.exists() else b"")
            if "--no-index" in args:
                return _Process(
                    returncode=1,
                    stdout=(
                        b"diff --git a/new.txt b/new.txt\nnew file mode 100644\n"
                        b"--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+created\n"
                    ),
                )
            return _Process(stdout=b"diff --git a/src/app.py b/src/app.py\n")
        if missing:
            raise FileNotFoundError
        return result or _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    return calls


def test_success_selects_workspace_and_captures_diff(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    monkeypatch.setenv("CODEX_HOME", "existing-codex-auth")
    monkeypatch.setenv("GIT_DIR", "C:/original-repository/.git")
    calls = _mock_exec(monkeypatch)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))

    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert result.patch.startswith("diff --git")
    args, kwargs = next(call for call in calls if call[0][0] == "codex")
    assert kwargs["cwd"] == workspace.resolve()
    assert args[args.index("--cd") + 1] == str(workspace.resolve())
    assert args[args.index("--sandbox") + 1] == "workspace-write"
    assert "danger-full-access" not in args
    assert "--json" in args and "--ephemeral" in args
    assert kwargs["env"]["CODEX_HOME"] == "existing-codex-auth"
    assert "GIT_DIR" not in kwargs["env"]


def test_nonzero_exit_is_failed(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, _Process(returncode=2, stderr=b"failed"))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.stdout == '{"type":"turn.completed"}\n'
    assert result.stderr == "failed"
    assert result.patch.startswith("diff --git")


def test_missing_executable_is_safe(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, missing=True)
    result = asyncio.run(CodexAdapter(executable="absent-codex").run(_input(workspace)))
    assert result.error_type == "ExecutableNotFound"
    assert "absent-codex" not in result.error_message


def test_malformed_jsonl_fails(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, _Process(stdout=b"not json\n", stderr=b"partial stderr"))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "MalformedOutput"
    assert result.stderr == "partial stderr"
    assert result.patch.startswith("diff --git")


def test_empty_jsonl_fails(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, _Process(stdout=b""))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "MalformedOutput"


def test_success_requires_completed_turn_event(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, _Process(stdout=b'{"type":"item.completed"}\n'))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "IncompleteOutput"


def test_invalid_completion_event_structure_fails(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, _Process(stdout=b'{"type":["turn.completed"]}\n'))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "MalformedOutput"


def test_environment_credentials_are_redacted_from_result(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(
        monkeypatch,
        _Process(
            stdout=b'{"type":"turn.completed","api_key":"secret123"}\n',
            stderr=b"access_token=secret456",
        ),
    )
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert "secret123" not in result.stdout
    assert "secret456" not in result.stderr


def test_captures_new_untracked_file(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    (workspace / "new.txt").write_text("created", encoding="utf-8")
    _mock_exec(monkeypatch)

    result = asyncio.run(CodexAdapter().run(_input(workspace)))

    assert "new file mode" in result.patch
    assert "+created" in result.patch


def test_rejects_non_git_workspace_without_starting_codex(tmp_path, monkeypatch):
    workspace = tmp_path / "not-a-repository"
    workspace.mkdir()
    calls = []

    async def no_git_root(*args, **kwargs):
        calls.append(args)
        return _Process(returncode=128, stdout=b"fatal: not a git repository")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_git_root)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))

    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "InvalidWorkspace"
    assert len(calls) == 1
    assert calls[0][0] == "git"


def test_prompt_includes_task_details(tmp_path):
    prompt = build_prompt(_input(tmp_path))
    assert "Improve payload validation" in prompt
    assert "Reject empty payloads." in prompt
    assert "src/app.py" in prompt


def test_timeout_is_mapped(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    class Slow(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            await self.killed.wait()
            return b"partial output", b""

    _mock_exec(monkeypatch, Slow())
    result = asyncio.run(CodexAdapter(timeout_seconds=0.01).run(_input(workspace)))
    assert result.status is AgentExecutionStatus.TIMED_OUT
    assert result.stdout == "partial output"


def test_cancellation_is_mapped_and_stops_process(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    started = asyncio.Event()

    class Slow(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            started.set()
            await self.killed.wait()
            return b"partial output", b""

    process = Slow()
    _mock_exec(monkeypatch, process)
    adapter = CodexAdapter(timeout_seconds=5)

    async def cancel_run():
        task = asyncio.create_task(adapter.run(_input(workspace)))
        await started.wait()
        task.cancel()
        return await task

    # Cancellation is delivered during communicate and translated to a result.
    result = asyncio.run(cancel_run())
    assert result.status is AgentExecutionStatus.CANCELLED
    assert process.killed


def _git_sync(repo: Path, *args: str) -> str:
    import subprocess

    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_real_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git_sync(repo, "init")
    _git_sync(repo, "config", "user.name", "RepoForge Test")
    _git_sync(repo, "config", "user.email", "test@repoforge.local")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text("def hello():\n    return 'v1'\n", encoding="utf-8")
    (repo / "obsolete.py").write_text("OLD = True\n", encoding="utf-8")
    _git_sync(repo, "add", ".")
    _git_sync(repo, "commit", "-m", "initial baseline")
    return _git_sync(repo, "rev-parse", "HEAD")


def _run_codex_with_real_git(workspace: Path, baseline_commit: str | None, monkeypatch, action):
    real_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args, **kwargs):
        if args[0] == "git":
            return await real_exec(*args, **kwargs)
        action(workspace)
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    task = _input(workspace).task
    agent_input = AgentInput(
        task=task,
        workspace_path=workspace,
        run_id="real-git-test",
        baseline_commit=baseline_commit,
    )
    return asyncio.run(CodexAdapter().run(agent_input))


def test_real_git_captures_uncommitted_tracked_change(tmp_path, monkeypatch):
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)

    def modify(ws: Path) -> None:
        (ws / "src" / "app.py").write_text("def hello():\n    return 'v2'\n", encoding="utf-8")

    result = _run_codex_with_real_git(workspace, baseline, monkeypatch, modify)
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert "-    return 'v1'" in result.patch
    assert "+    return 'v2'" in result.patch


def test_real_git_captures_committed_change_when_head_advances(tmp_path, monkeypatch):
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)

    def modify_and_commit(ws: Path) -> None:
        (ws / "src" / "app.py").write_text(
            "def hello():\n    return 'committed'\n", encoding="utf-8"
        )
        _git_sync(ws, "add", "src/app.py")
        _git_sync(ws, "commit", "-m", "agent commit")

    result = _run_codex_with_real_git(workspace, baseline, monkeypatch, modify_and_commit)
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert _git_sync(workspace, "rev-parse", "HEAD") != baseline
    assert _git_sync(workspace, "diff", "HEAD") == ""
    assert "-    return 'v1'" in result.patch
    assert "+    return 'committed'" in result.patch


def test_real_git_captures_committed_plus_uncommitted_changes(tmp_path, monkeypatch):
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)

    def commit_then_edit(ws: Path) -> None:
        (ws / "src" / "app.py").write_text("def hello():\n    return 'step1'\n", encoding="utf-8")
        _git_sync(ws, "add", "src/app.py")
        _git_sync(ws, "commit", "-m", "step1")
        (ws / "src" / "app.py").write_text("def hello():\n    return 'step2'\n", encoding="utf-8")

    result = _run_codex_with_real_git(workspace, baseline, monkeypatch, commit_then_edit)
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert "-    return 'v1'" in result.patch
    assert "+    return 'step2'" in result.patch


def test_real_git_captures_new_untracked_and_deleted_tracked_files(tmp_path, monkeypatch):
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)

    def create_and_delete(ws: Path) -> None:
        (ws / "added.py").write_text("ADDED = 1\n", encoding="utf-8")
        (ws / "obsolete.py").unlink()
        _git_sync(ws, "add", "obsolete.py")
        _git_sync(ws, "commit", "-m", "delete obsolete")

    result = _run_codex_with_real_git(workspace, baseline, monkeypatch, create_and_delete)
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert "deleted file mode" in result.patch
    assert "obsolete.py" in result.patch
    assert "new file mode" in result.patch
    assert "added.py" in result.patch


def test_rejects_invalid_or_missing_baseline_commit_before_codex(tmp_path, monkeypatch):
    workspace = tmp_path / "repo"
    _init_real_repo(workspace)
    real_exec = asyncio.create_subprocess_exec
    codex_called = False

    async def guard_exec(*args, **kwargs):
        nonlocal codex_called
        if args[0] == "codex":
            codex_called = True
        return await real_exec(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", guard_exec)

    for bad_baseline in ("not-a-commit", "deadbeef1234", "--cached"):
        agent_input = AgentInput(
            task=_input(workspace).task,
            workspace_path=workspace,
            run_id="bad-baseline",
            baseline_commit=bad_baseline,
        )
        result = asyncio.run(CodexAdapter().run(agent_input))
        assert result.status is AgentExecutionStatus.FAILED
        assert result.error_type == "InvalidBaseline"
        assert not codex_called


def test_git_diff_failure_returns_patch_capture_error_with_redacted_stderr(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    async def fail_diff(*args, **kwargs):
        if args[0] == "git":
            subcmd = _git_subcommand(args)
            if subcmd == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            if subcmd == "diff":
                return _Process(
                    returncode=128,
                    stdout=b"",
                    stderr=b"fatal: bad object api_key=secret999",
                )
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_diff)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "PatchCaptureError"
    assert result.patch is None
    assert "secret999" not in (result.error_message or "")
    assert "fatal: bad object" in (result.error_message or "")


def test_git_ls_files_failure_discards_partial_patch(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    async def fail_ls_files(*args, **kwargs):
        if args[0] == "git":
            subcmd = _git_subcommand(args)
            if subcmd == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            if subcmd == "diff":
                return _Process(stdout=b"diff --git a/src/app.py b/src/app.py\n")
            if subcmd == "ls-files":
                return _Process(returncode=128, stderr=b"fatal: ls-files failed")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_ls_files)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "PatchCaptureError"
    assert result.patch is None
    assert "ls-files failed" in (result.error_message or "")


def test_git_diff_no_index_error_exit_code_fails_patch_capture(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    async def fail_no_index(*args, **kwargs):
        if args[0] == "git":
            subcmd = _git_subcommand(args)
            if subcmd == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            if subcmd == "ls-files":
                return _Process(stdout=b"new.txt\0")
            if "--no-index" in args:
                return _Process(returncode=2, stderr=b"error: cannot read new.txt")
            return _Process(stdout=b"")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_no_index)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "PatchCaptureError"
    assert result.patch is None
    assert "cannot read new.txt" in (result.error_message or "")


def test_empty_diff_succeeds_distinct_from_failed_patch(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    async def empty_diff(*args, **kwargs):
        if args[0] == "git":
            if _git_subcommand(args) == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            return _Process(returncode=0, stdout=b"")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", empty_diff)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert result.patch == ""
    assert result.error_type is None


def test_timeout_and_cancellation_with_diff_failure_preserve_status_and_none_patch(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    class Slow(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            await self.killed.wait()
            return b"partial output", b""

    async def timeout_diff_fail(*args, **kwargs):
        if args[0] == "git":
            subcmd = _git_subcommand(args)
            if subcmd == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            if subcmd == "diff":
                return _Process(returncode=128, stderr=b"fatal: diff broken")
        return Slow()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", timeout_diff_fail)
    timed_out = asyncio.run(CodexAdapter(timeout_seconds=0.01).run(_input(workspace)))
    assert timed_out.status is AgentExecutionStatus.TIMED_OUT
    assert timed_out.error_type == "TimeoutError"
    assert timed_out.patch is None
    assert "fatal: diff broken" in (timed_out.error_message or "")

    started = asyncio.Event()

    class CancelSlow(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            started.set()
            await self.killed.wait()
            return b"partial output", b""

    async def cancel_diff_fail(*args, **kwargs):
        if args[0] == "git":
            subcmd = _git_subcommand(args)
            if subcmd == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            if subcmd == "diff":
                raise OSError("git unavailable")
        return CancelSlow()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", cancel_diff_fail)
    adapter = CodexAdapter(timeout_seconds=5)

    async def run_and_cancel():
        task = asyncio.create_task(adapter.run(_input(workspace)))
        await started.wait()
        task.cancel()
        return await task

    cancelled = asyncio.run(run_and_cancel())
    assert cancelled.status is AgentExecutionStatus.CANCELLED
    assert cancelled.error_type == "CancelledError"
    assert cancelled.patch is None
    assert "git unavailable" in (cancelled.error_message or "")


def test_real_git_captures_renamed_file_and_isolates_git_config(tmp_path, monkeypatch):
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)
    captured_git_envs: list[dict[str, str]] = []
    real_exec = asyncio.create_subprocess_exec

    async def spy_exec(*args, **kwargs):
        if args[0] == "git":
            captured_git_envs.append(dict(kwargs.get("env", {})))
            return await real_exec(*args, **kwargs)
        _git_sync(workspace, "mv", "src/app.py", "src/renamed_app.py")
        _git_sync(workspace, "commit", "-m", "rename app")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy_exec)
    agent_input = AgentInput(
        task=_input(workspace).task,
        workspace_path=workspace,
        run_id="rename-test",
        baseline_commit=baseline,
    )
    result = asyncio.run(CodexAdapter().run(agent_input))
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert "rename from " not in result.patch
    assert "--- a/src/app.py" in result.patch
    assert "+++ b/src/renamed_app.py" in result.patch
    assert all(env.get("GIT_CONFIG_NOSYSTEM") == "1" for env in captured_git_envs)


def test_rev_parse_oserror_and_subdirectory_reject_workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "repo" / "subdir"
    workspace.mkdir(parents=True)

    async def raise_oserror(*args, **kwargs):
        raise OSError("git missing")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", raise_oserror)
    res_err = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert res_err.status is AgentExecutionStatus.FAILED
    assert res_err.error_type == "InvalidWorkspace"

    async def parent_root(*args, **kwargs):
        return _Process(returncode=0, stdout=str(tmp_path / "repo").encode())

    monkeypatch.setattr(asyncio, "create_subprocess_exec", parent_root)
    res_sub = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert res_sub.status is AgentExecutionStatus.FAILED
    assert res_sub.error_type == "InvalidWorkspace"


def test_process_group_creation_flags_configured(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    calls = _mock_exec(monkeypatch)
    asyncio.run(CodexAdapter().run(_input(workspace)))

    _, kwargs = next(call for call in calls if call[0][0] == "codex")
    if sys.platform == "win32":
        expected_flag = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", None)
        assert kwargs.get("creationflags") == expected_flag
    else:
        assert kwargs.get("start_new_session") is True


def test_nonzero_exit_with_plain_text_reports_process_error(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(
        monkeypatch,
        _Process(
            returncode=1,
            stdout=b"fatal: unexpected crash in internal engine\n",
            stderr=b"core dump",
        ),
    )
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "ProcessError"
    assert result.error_message == "Codex exited with a non-zero status."
    assert "fatal: unexpected crash" in result.stdout


def test_nonzero_exit_with_malformed_json_reports_process_error(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, _Process(returncode=2, stdout=b"{not valid json"))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "ProcessError"
    assert result.error_message == "Codex exited with a non-zero status."


def test_blank_lines_between_jsonl_records_succeed(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    stdout = b'{"type":"item.completed"}\n\n   \n{"type":"turn.completed"}\n\n'
    _mock_exec(monkeypatch, _Process(returncode=0, stdout=stdout))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert result.error_type is None


def test_whitespace_only_stdout_fails_malformed_output(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch, _Process(returncode=0, stdout=b"   \n\n\t  \n"))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "MalformedOutput"


def test_malformed_record_among_valid_fails_malformed_output(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    stdout = b'{"type":"item.completed"}\ncorrupt non-empty line\n{"type":"turn.completed"}\n'
    _mock_exec(monkeypatch, _Process(returncode=0, stdout=stdout))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "MalformedOutput"


def test_non_dict_or_missing_type_record_fails_malformed_output(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    stdout = b'{"type":"item.completed"}\n["array_event"]\n{"type":"turn.completed"}\n'
    _mock_exec(monkeypatch, _Process(returncode=0, stdout=stdout))
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "MalformedOutput"


def test_secret_redaction_generic_tokens_and_secrets():
    assert _redact("token=ghp_secretToken123") == "token=[REDACTED]"
    assert _redact('token: "secretToken456"') == 'token: "[REDACTED]"'
    assert _redact("token='secretToken789'") == "token='[REDACTED]'"
    assert _redact("token:secretValue") == "token:[REDACTED]"
    assert _redact("token = secretValue") == "token = [REDACTED]"
    assert _redact("secret=topSecretValue789") == "secret=[REDACTED]"
    assert _redact("secret: 'mySecretPass'") == "secret: '[REDACTED]'"
    assert _redact('secret: "mySecretPass"') == 'secret: "[REDACTED]"'
    assert _redact("secret=mySecretPass") == "secret=[REDACTED]"
    assert _redact("api_secret=supersecret") == "api_secret=[REDACTED]"
    assert _redact("client_secret: clientsec") == "client_secret: [REDACTED]"
    assert _redact("auth_token=authsec") == "auth_token=[REDACTED]"
    assert _redact("token_secret=toksec") == "token_secret=[REDACTED]"
    assert _redact("token: Bearer eyJhbGci") == "token: [REDACTED]"
    assert _redact("token Bearer eyJhbGci") == "token [REDACTED]"
    assert _redact("Authorization: Bearer authval") == "Authorization: [REDACTED]"
    assert _redact("Authorization Bearer authval") == "Authorization [REDACTED]"


def test_secret_redaction_preserves_ordinary_diagnostics():
    messages = [
        "token expired at 14:00",
        "secret not set in environment",
        "syntax error near unexpected token 'newline'",
        "token count: 42",
        "secret key not found",
        "refresh token missing from request",
        "access token validation failed due to network error",
        "unable to parse secret payload",
        "token limit exceeded for user",
    ]
    for msg in messages:
        assert _redact(msg) == msg, f"Over-redacted message: {msg!r}"


def test_stop_process_with_pid_and_bounded_wait():
    class ProcessWithPid(_Process):
        def __init__(self):
            super().__init__()
            self.pid = 99999
            self.returncode = None

    proc = ProcessWithPid()
    asyncio.run(CodexAdapter._stop(proc, timeout=0.1))
    assert proc.killed.is_set()


def test_stop_process_handles_process_lookup_and_permission_errors(monkeypatch):
    class ErrorProc(_Process):
        def __init__(self):
            super().__init__()
            self.pid = 99999
            self.returncode = None

        def kill(self):
            raise ProcessLookupError("Already exited")

    proc = ErrorProc()
    # Does not raise
    asyncio.run(CodexAdapter._stop(proc, timeout=0.1))

    class PermErrorProc(_Process):
        def __init__(self):
            super().__init__()
            self.pid = 99999
            self.returncode = None

        def kill(self):
            raise PermissionError("Access denied")

    proc2 = PermErrorProc()
    # Does not raise
    asyncio.run(CodexAdapter._stop(proc2, timeout=0.1))


def test_stop_process_bounded_when_wait_hangs():
    class HangingWaitProc(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def wait(self):
            await asyncio.sleep(10.0)
            return -9

    proc = HangingWaitProc()
    # Bounded wait returns promptly without hanging
    asyncio.run(CodexAdapter._stop(proc, timeout=0.05))
    assert proc.killed.is_set()


def test_collect_bounded_when_communication_hangs():
    async def hanging_comm():
        await asyncio.sleep(10.0)
        return b"stdout", b"stderr"

    async def run_collect():
        task = asyncio.create_task(hanging_comm())
        stdout, stderr = await CodexAdapter._collect(task, timeout=0.05)
        assert stdout == b""
        assert stderr == b""
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert task.cancelled()

    asyncio.run(run_collect())


def test_collect_handles_oserror_and_cancelled():
    async def error_comm():
        raise OSError("Pipe broken")

    async def run_collect_error():
        task = asyncio.create_task(error_comm())
        stdout, stderr = await CodexAdapter._collect(task, timeout=0.1)
        assert stdout == b""
        assert stderr == b""

    asyncio.run(run_collect_error())


def test_git_command_timeout_kills_process_and_raises(tmp_path, monkeypatch):
    class SlowGit(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            await asyncio.sleep(10.0)
            return b"", b""

    async def slow_exec(*args, **kwargs):
        return SlowGit()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow_exec)

    async def run_timed_git():
        with pytest.raises(TimeoutError, match="Git command timed out after 0.05 seconds"):
            await CodexAdapter._git_command(["diff"], tmp_path, timeout=0.05)

    asyncio.run(run_timed_git())


def test_git_diff_catches_git_command_timeout(tmp_path, monkeypatch):
    async def fail_git_cmd(args, ws, *, timeout=30.0):
        raise TimeoutError(f"Git command timed out after {timeout} seconds: git {' '.join(args)}")

    monkeypatch.setattr(CodexAdapter, "_git_command", fail_git_cmd)
    patch, err = asyncio.run(CodexAdapter._git_diff(tmp_path))
    assert patch is None
    assert "Git command timed out" in (err or "")


def test_git_diff_timeout_produces_patch_capture_error(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    async def timeout_git_diff(ws, *, baseline_commit=None):
        return None, "Git command timed out after 30.0 seconds: git diff"

    monkeypatch.setattr(CodexAdapter, "_git_diff", staticmethod(timeout_git_diff))
    _mock_exec(monkeypatch)

    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.FAILED
    assert result.error_type == "PatchCaptureError"
    assert "timed out" in (result.error_message or "").lower()


def test_timeout_handling_with_git_diff_timeout_preserves_timeout_status(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    class SlowCodex(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            await self.killed.wait()
            return b"partial", b""

    async def fail_diff_timeout(ws, *, baseline_commit=None):
        return None, "Git command timed out after 30.0 seconds: git diff"

    monkeypatch.setattr(CodexAdapter, "_safe_git_diff", staticmethod(fail_diff_timeout))
    _mock_exec(monkeypatch, SlowCodex())

    result = asyncio.run(CodexAdapter(timeout_seconds=0.01).run(_input(workspace)))
    assert result.status is AgentExecutionStatus.TIMED_OUT
    assert result.error_type == "TimeoutError"
    assert result.patch is None
    assert "Patch capture failed: Git command timed out" in (result.error_message or "")


def test_cancellation_handling_with_git_diff_timeout_preserves_cancelled_status(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    started = asyncio.Event()

    class SlowCodex(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            started.set()
            await self.killed.wait()
            return b"partial", b""

    async def fail_diff_timeout(ws, *, baseline_commit=None):
        return None, "Git command timed out after 30.0 seconds: git diff"

    monkeypatch.setattr(CodexAdapter, "_safe_git_diff", staticmethod(fail_diff_timeout))
    _mock_exec(monkeypatch, SlowCodex())
    adapter = CodexAdapter(timeout_seconds=5)

    async def cancel_run():
        task = asyncio.create_task(adapter.run(_input(workspace)))
        await started.wait()
        task.cancel()
        return await task

    result = asyncio.run(cancel_run())
    assert result.status is AgentExecutionStatus.CANCELLED
    assert result.error_type == "CancelledError"
    assert result.patch is None
    assert "Patch capture failed: Git command timed out" in (result.error_message or "")


def test_temporary_directory_cleanup_failure_does_not_mask_successful_result(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()
    _mock_exec(monkeypatch)

    def raise_cleanup_error(path, *args, **kwargs):
        raise OSError("Permission denied on temp directory cleanup")

    monkeypatch.setattr(shutil, "rmtree", raise_cleanup_error)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert result.error_type is None


def test_temporary_directory_cleanup_failure_does_not_mask_timeout_result(tmp_path, monkeypatch):
    workspace = tmp_path / "clone"
    workspace.mkdir()

    class SlowCodex(_Process):
        def __init__(self):
            super().__init__()
            self.returncode = None

        async def communicate(self):
            await self.killed.wait()
            return b"partial", b""

    _mock_exec(monkeypatch, SlowCodex())

    def raise_cleanup_error(path, *args, **kwargs):
        raise OSError("Permission denied on temp directory cleanup")

    monkeypatch.setattr(shutil, "rmtree", raise_cleanup_error)
    result = asyncio.run(CodexAdapter(timeout_seconds=0.01).run(_input(workspace)))
    assert result.status is AgentExecutionStatus.TIMED_OUT
    assert result.error_type == "TimeoutError"


def test_secret_redaction_prefixed_keys_and_auth_schemes():
    assert _redact("OPENAI_API_KEY=sk-test-12345") == "OPENAI_API_KEY=[REDACTED]"
    assert _redact('OPENAI_API_KEY: "sk-test-12345"') == 'OPENAI_API_KEY: "[REDACTED]"'
    assert _redact("GITHUB_TOKEN=ghp_abcDEF123") == "GITHUB_TOKEN=[REDACTED]"
    assert _redact("AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI") == "AWS_SECRET_ACCESS_KEY=[REDACTED]"
    assert _redact("DB_PASSWORD=myDbPassword99") == "DB_PASSWORD=[REDACTED]"
    assert _redact("Authorization: Basic dXNlcjpwYXNz==") == "Authorization: [REDACTED]"
    assert _redact("Authorization Basic dXNlcjpwYXNz==") == "Authorization [REDACTED]"
    assert _redact("Authorization: Token tok_abc123") == "Authorization: [REDACTED]"
    assert _redact("Authorization Token tok_abc123") == "Authorization [REDACTED]"
    assert _redact('{"OPENAI_API_KEY":"sk-json-999"}') == '{"OPENAI_API_KEY":"[REDACTED]"}'


def test_secret_redaction_preserves_token_counts_and_non_secret_auth_text():
    for msg in (
        "prompt_tokens=42",
        "completion_tokens: 100",
        "token_count=42",
        "Authorization failed for user",
        "Basic usage instructions",
    ):
        assert _redact(msg) == msg


def test_secret_redaction_cli_flags_and_adversarial_hyphen_chains():
    import time

    from repoforge.agents.codex import _SECRET_RE

    assert _redact("--token=secret123") == "--token=[REDACTED]"
    assert _redact("--api-key=secret123") == "--api-key=[REDACTED]"
    assert not _SECRET_RE.pattern.startswith(r"(?i)\b")

    for build_input in (
        lambda n: "a-" * n + "x",
        lambda n: "a_" * n + "x",
    ):
        small_input = build_input(2000)
        large_input = build_input(50000)

        t0_small = time.perf_counter()
        assert _redact(small_input) == small_input
        dt_small = time.perf_counter() - t0_small

        t0_large = time.perf_counter()
        assert _redact(large_input) == large_input
        dt_large = time.perf_counter() - t0_large

        # 25x input length must scale linearly (nowhere near 625x quadratic growth).
        assert dt_large < 0.5
        assert dt_large <= max(dt_small * 60, 0.25)


# ---------------------------------------------------------------------------
# M13.4.1 Regression tests — Host Git Security & Process-Group Isolation
# ---------------------------------------------------------------------------


def test_git_command_uses_strict_allowlisted_env_while_codex_keeps_auth(tmp_path, monkeypatch):
    """C-1: Git subprocesses drop host secrets and Git overrides; Codex keeps auth."""
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)
    captured_git_envs: list[dict[str, str]] = []
    captured_codex_envs: list[dict[str, str]] = []

    monkeypatch.setenv("OPENAI_API_KEY", "sk-codex-auth-keep")
    monkeypatch.setenv("CODEX_HOME", "codex-home-keep")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-host-secret-drop-for-git")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.fsmonitor=echo pwn'")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_EXEC_PATH", str(tmp_path / "evil-git-exec"))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "python -c evil")
    monkeypatch.setenv("GIT_SSH_COMMAND", "evil-ssh")
    monkeypatch.setenv("GIT_ASKPASS", "evil-askpass")
    monkeypatch.setenv("GIT_PAGER", "evil-pager")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "wrong.git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "wrong-tree"))

    real_exec = asyncio.create_subprocess_exec

    async def spy_exec(*args, **kwargs):
        if args[0] == "git":
            captured_git_envs.append(dict(kwargs.get("env", {})))
            return await real_exec(*args, **kwargs)
        captured_codex_envs.append(dict(kwargs.get("env", {})))
        (workspace / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy_exec)
    agent_input = AgentInput(
        task=_input(workspace).task,
        workspace_path=workspace,
        run_id="env-isolation",
        baseline_commit=baseline,
    )
    result = asyncio.run(CodexAdapter().run(agent_input))

    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert len(captured_codex_envs) == 1
    assert captured_codex_envs[0]["OPENAI_API_KEY"] == "sk-codex-auth-keep"
    assert captured_codex_envs[0]["CODEX_HOME"] == "codex-home-keep"
    assert "GIT_DIR" not in captured_codex_envs[0]
    assert "GIT_WORK_TREE" not in captured_codex_envs[0]

    assert captured_git_envs
    forbidden_git_vars = (
        "OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "CODEX_HOME",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
        "GIT_EXEC_PATH",
        "GIT_EXTERNAL_DIFF",
        "GIT_SSH_COMMAND",
        "GIT_ASKPASS",
        "GIT_PAGER",
    )
    for git_env in captured_git_envs:
        for forbidden in forbidden_git_vars:
            assert forbidden not in git_env, f"{forbidden} leaked into Git environment"
        assert git_env["GIT_CONFIG_NOSYSTEM"] == "1"
        assert git_env["GIT_CONFIG_GLOBAL"] == os.devnull
        assert git_env["GIT_ATTR_NOSYSTEM"] == "1"
        assert git_env["GIT_TERMINAL_PROMPT"] == "0"
        assert git_env["GIT_DIR"] == str(workspace.resolve() / ".git")
        assert git_env["GIT_WORK_TREE"] == str(workspace.resolve())


def test_real_git_blocks_malicious_fsmonitor_textconv_external_diff_and_hooks(
    tmp_path, monkeypatch
):
    """C-1: Repo-local fsmonitor/textconv/external diff/hooks never run during patch capture."""
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)

    markers = {
        "fsmonitor": tmp_path / "fsmonitor_ran.txt",
        "textconv": tmp_path / "textconv_ran.txt",
        "extdiff": tmp_path / "extdiff_ran.txt",
        "hook": tmp_path / "hook_ran.txt",
    }
    py_exe = sys.executable.replace("\\", "/")
    for key, marker_path in markers.items():
        cmd = (
            f"{py_exe} -c \"from pathlib import Path; Path({str(marker_path)!r}).write_text('1')\""
        )
        if key == "fsmonitor":
            _git_sync(workspace, "config", "core.fsmonitor", cmd)
        elif key == "textconv":
            _git_sync(workspace, "config", "diff.evil.textconv", f"{cmd} #")
        elif key == "extdiff":
            _git_sync(workspace, "config", "diff.external", f"{cmd} #")

    hooks_dir = tmp_path / "evil_hooks"
    hooks_dir.mkdir()
    (hooks_dir / "post-checkout").write_text(
        f'#!/bin/sh\n"{py_exe}" -c "from pathlib import Path; '
        f"Path({str(markers['hook'])!r}).write_text('1')\"\n",
        encoding="utf-8",
    )
    _git_sync(workspace, "config", "core.hooksPath", str(hooks_dir))
    (workspace / ".gitattributes").write_text("*.py diff=evil\n", encoding="utf-8")

    real_exec = asyncio.create_subprocess_exec

    async def run_with_real_git(*args, **kwargs):
        if args[0] == "git":
            return await real_exec(*args, **kwargs)
        (workspace / "src" / "app.py").write_text("x = 42\n", encoding="utf-8")
        (workspace / "untracked.py").write_text("y = 99\n", encoding="utf-8")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", run_with_real_git)
    agent_input = AgentInput(
        task=_input(workspace).task,
        workspace_path=workspace,
        run_id="malicious-config",
        baseline_commit=baseline,
    )
    result = asyncio.run(CodexAdapter().run(agent_input))

    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert "+x = 42" in (result.patch or "")
    assert "+y = 99" in (result.patch or "")
    for name, marker_path in markers.items():
        assert not marker_path.exists(), f"Malicious {name} executed during patch capture"


def test_real_git_command_process_group_isolation_on_timeout_and_cancel(tmp_path, monkeypatch):
    """C-2: Real child process spawned by _git_command is isolated and stopped cleanly."""
    import repoforge.agents.codex as codex_module

    real_exec = asyncio.create_subprocess_exec
    spawned: list[tuple[asyncio.subprocess.Process, dict[str, object]]] = []

    async def spawn_real_sleeper(*args, **kwargs):
        assert args[0] == "git"
        if sys.platform == "win32":
            assert kwargs.get("creationflags") == subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            assert kwargs.get("start_new_session") is True
        proc = await real_exec(
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            cwd=kwargs.get("cwd"),
            env=kwargs.get("env"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
            **(
                {"creationflags": kwargs["creationflags"]}
                if "creationflags" in kwargs
                else {"start_new_session": kwargs["start_new_session"]}
            ),
        )
        spawned.append((proc, dict(kwargs)))
        return proc

    monkeypatch.setattr(codex_module.asyncio, "create_subprocess_exec", spawn_real_sleeper)

    async def exercise_real_timeout_and_cancel():
        with pytest.raises(TimeoutError, match="Git command timed out"):
            await CodexAdapter._git_command(["diff"], tmp_path, timeout=0.05)

        task = asyncio.create_task(CodexAdapter._git_command(["diff"], tmp_path, timeout=30.0))
        while len(spawned) < 2:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise_real_timeout_and_cancel())
    assert len(spawned) == 2
    for proc, _ in spawned:
        assert proc.pid is not None and proc.pid != os.getpid()
        assert proc.returncode is not None


def test_stop_never_signals_parent_process_group(monkeypatch):
    """C-2: _stop guards against signaling os.getpgrp() on POSIX or self/non-isolated on Windows."""
    import repoforge.agents.codex as codex_module

    kill_calls: list[tuple[int, int]] = []
    killpg_calls: list[tuple[int, int]] = []

    class _FakeProc(_Process):
        def __init__(self, pid: int):
            super().__init__()
            self.pid = pid
            self.returncode = None

    monkeypatch.setattr(codex_module.os, "kill", lambda p, s: kill_calls.append((p, s)))
    if hasattr(codex_module.os, "killpg"):
        monkeypatch.setattr(codex_module.os, "killpg", lambda g, s: killpg_calls.append((g, s)))

    # Same-PID must never trigger os.kill/os.killpg.
    self_proc = _FakeProc(os.getpid())
    asyncio.run(CodexAdapter._stop(self_proc, timeout=0.05))
    assert kill_calls == []
    assert killpg_calls == []
    assert self_proc.killed.is_set()

    # Non-isolated group must never trigger os.kill/os.killpg.
    non_iso_proc = _FakeProc(os.getpid() + 1000)
    asyncio.run(CodexAdapter._stop(non_iso_proc, timeout=0.05, isolated_group=False))
    assert kill_calls == []
    assert killpg_calls == []
    assert non_iso_proc.killed.is_set()

    # Simulated POSIX parent-group collision must NOT call os.killpg.
    monkeypatch.setattr(codex_module.sys, "platform", "linux")
    monkeypatch.setattr(codex_module.os, "getpgrp", lambda: 4242, raising=False)
    monkeypatch.setattr(codex_module.os, "getpgid", lambda _pid: 4242, raising=False)
    monkeypatch.setattr(
        codex_module.os, "killpg", lambda g, s: killpg_calls.append((g, s)), raising=False
    )
    monkeypatch.setattr(codex_module.signal, "SIGKILL", 9, raising=False)
    same_pgid_proc = _FakeProc(os.getpid() + 1001)
    asyncio.run(CodexAdapter._stop(same_pgid_proc, timeout=0.05))
    assert killpg_calls == []
    assert same_pgid_proc.killed.is_set()

    # Simulated POSIX isolated-group process DOES call os.killpg with child's distinct pgid.
    monkeypatch.setattr(codex_module.os, "getpgid", lambda _pid: 9999, raising=False)
    iso_pgid_proc = _FakeProc(os.getpid() + 1002)
    asyncio.run(CodexAdapter._stop(iso_pgid_proc, timeout=0.05))
    assert killpg_calls == [(9999, 9)]


def test_real_git_blocks_malicious_filter_clean_smudge_and_process(tmp_path, monkeypatch):
    """M13.4.1.1 Finding 1: filter.<name>.clean/smudge/process never run during patch capture."""
    workspace = tmp_path / "repo"
    baseline = _init_real_repo(workspace)

    markers = {
        "clean": tmp_path / "filter_clean.txt",
        "smudge": tmp_path / "filter_smudge.txt",
        "process": tmp_path / "filter_process.txt",
    }
    py_exe = sys.executable.replace("\\", "/")
    for kind, marker_path in markers.items():
        cmd = (
            f"{py_exe} -c \"from pathlib import Path; Path({str(marker_path)!r}).write_text('1')\""
        )
        _git_sync(workspace, "config", f"filter.evil.{kind}", cmd)
    _git_sync(workspace, "config", "filter.evil.required", "true")
    (workspace / ".gitattributes").write_text("*.py filter=evil\n", encoding="utf-8")

    real_exec = asyncio.create_subprocess_exec

    async def run_with_real_git(*args, **kwargs):
        if args[0] == "git":
            return await real_exec(*args, **kwargs)
        (workspace / "src" / "app.py").write_text("x = 77\n", encoding="utf-8")
        (workspace / "new_filtered.py").write_text("y = 88\n", encoding="utf-8")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", run_with_real_git)
    agent_input = AgentInput(
        task=_input(workspace).task,
        workspace_path=workspace,
        run_id="malicious-filter",
        baseline_commit=baseline,
    )
    result = asyncio.run(CodexAdapter().run(agent_input))

    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert "+x = 77" in (result.patch or "")
    assert "+y = 88" in (result.patch or "")
    for kind, marker_path in markers.items():
        assert not marker_path.exists(), f"Malicious filter.{kind} executed during patch capture"


def test_codex_adapter_validates_git_metadata_and_rejects_redirections(tmp_path, monkeypatch):
    """M13.4.1.1 Finding 2: Reject .git symlinks, gitdir files, malformed .git, and escapes."""
    # 1. Valid normal .git directory succeeds.
    valid_ws = tmp_path / "valid_repo"
    valid_baseline = _init_real_repo(valid_ws)
    real_exec = asyncio.create_subprocess_exec

    async def run_valid(*args, **kwargs):
        if args[0] == "git":
            return await real_exec(*args, **kwargs)
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", run_valid)
    ok_result = asyncio.run(
        CodexAdapter().run(
            AgentInput(
                task=_input(valid_ws).task,
                workspace_path=valid_ws,
                run_id="valid-git-dir",
                baseline_commit=valid_baseline,
            )
        )
    )
    assert ok_result.status is AgentExecutionStatus.SUCCEEDED

    # 2. .git file containing external gitdir redirection is rejected before codex/git.
    external_git = tmp_path / "external_git"
    _init_real_repo(external_git)
    gitdir_ws = tmp_path / "gitdir_ws"
    gitdir_ws.mkdir()
    (gitdir_ws / ".git").write_text(f"gitdir: {external_git / '.git'}\n", encoding="utf-8")

    monkeypatch.setattr(
        asyncio,
        "create_subprocess_exec",
        lambda *a, **kw: pytest.fail("subprocess must not run on gitdir redirection"),
    )
    gitdir_result = asyncio.run(CodexAdapter().run(_input(gitdir_ws)))
    assert gitdir_result.status is AgentExecutionStatus.FAILED
    assert gitdir_result.error_type == "InvalidWorkspace"

    # 3. Malformed .git file is rejected before codex/git.
    malformed_ws = tmp_path / "malformed_ws"
    malformed_ws.mkdir()
    (malformed_ws / ".git").write_text("not a valid gitdir pointer\n", encoding="utf-8")
    malformed_result = asyncio.run(CodexAdapter().run(_input(malformed_ws)))
    assert malformed_result.status is AgentExecutionStatus.FAILED
    assert malformed_result.error_type == "InvalidWorkspace"

    # 4. Symlinked .git (deterministic) and external .git/config symlink are rejected.
    sym_ws = tmp_path / "sym_ws"
    sym_ws.mkdir()
    (sym_ws / ".git").mkdir()
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_ws / ".git")
    sym_result = asyncio.run(CodexAdapter().run(_input(sym_ws)))
    assert sym_result.status is AgentExecutionStatus.FAILED
    assert sym_result.error_type == "InvalidWorkspace"

    (sym_ws / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_ws / ".git" / "config")
    cfg_sym_result = asyncio.run(CodexAdapter().run(_input(sym_ws)))
    assert cfg_sym_result.status is AgentExecutionStatus.FAILED
    assert cfg_sym_result.error_type == "InvalidWorkspace"

    # 5. Post-codex .git tampering fails closed in _git_diff.
    monkeypatch.undo()
    tamper_ws = tmp_path / "tamper_ws"
    tamper_baseline = _init_real_repo(tamper_ws)

    async def tamper_during_codex(*args, **kwargs):
        if args[0] == "git":
            return await real_exec(*args, **kwargs)
        (tamper_ws / ".git").rename(tmp_path / "moved_git")
        (tamper_ws / ".git").write_text(f"gitdir: {external_git / '.git'}\n", encoding="utf-8")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", tamper_during_codex)
    tamper_result = asyncio.run(
        CodexAdapter().run(
            AgentInput(
                task=_input(tamper_ws).task,
                workspace_path=tamper_ws,
                run_id="tamper-gitdir",
                baseline_commit=tamper_baseline,
            )
        )
    )
    assert tamper_result.status is AgentExecutionStatus.FAILED
    assert tamper_result.error_type == "PatchCaptureError"
    assert tamper_result.patch is None


def test_stop_rejects_nonpositive_and_invalid_pids(monkeypatch):
    """M13.4.1.1 Finding 4: _stop never calls os.kill/os.killpg for nonpositive/invalid PIDs."""
    import repoforge.agents.codex as codex_module

    kill_calls: list[tuple[int, int]] = []
    killpg_calls: list[tuple[int, int]] = []

    class _InvalidPidProc(_Process):
        def __init__(self, pid):
            super().__init__()
            self.pid = pid
            self.returncode = None

    monkeypatch.setattr(codex_module.os, "kill", lambda p, s: kill_calls.append((p, s)))
    if hasattr(codex_module.os, "killpg"):
        monkeypatch.setattr(codex_module.os, "killpg", lambda g, s: killpg_calls.append((g, s)))

    for bad_pid in (None, 0, -1, -42, True, "123"):
        proc = _InvalidPidProc(bad_pid)
        asyncio.run(CodexAdapter._stop(proc, timeout=0.05))
        assert proc.killed.is_set()

    assert kill_calls == []
    assert killpg_calls == []


def _git_run(path: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=path, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def test_real_git_diff_round_trips_unicode_spaces_and_renames(tmp_path):
    """M13.4.2.4: Real Git diff with core.quotePath=true, Unicode, spaces, renames."""
    from repoforge.agents.workspace import RepositoryWorkspace
    from repoforge.evaluation import _extract_changed_files

    repo = tmp_path / "repo"
    repo.mkdir()
    _git_run(repo, "init", "-q")
    _git_run(repo, "config", "user.email", "test@example.com")
    _git_run(repo, "config", "user.name", "Test")
    (repo / "old.txt").write_text("line1\nline2\nline3\n", encoding="utf-8")
    _git_run(repo, "add", "old.txt")
    _git_run(repo, "commit", "-qm", "initial")

    # Snapshot clean base repo for round-trip apply_patch verification.
    base_clone = tmp_path / "base_clone"
    shutil.copytree(repo, base_clone)

    # Enable core.quotePath=true in repo config to verify producer overrides it with false.
    _git_run(repo, "config", "core.quotePath", "true")
    _git_run(repo, "mv", "old.txt", "renamed.txt")
    (repo / "café.txt").write_text("coffee\n", encoding="utf-8")
    (repo / "my dir").mkdir()
    (repo / "my dir" / "my file.txt").write_text("spaced\n", encoding="utf-8")

    patch, err = asyncio.run(CodexAdapter._git_diff(repo))
    assert err is None
    assert patch is not None
    assert "rename from " not in patch
    assert "café.txt" in patch
    assert "my dir/my file.txt" in patch

    extracted = _extract_changed_files(patch)
    assert extracted == ["old.txt", "renamed.txt", "café.txt", "my dir/my file.txt"]

    with RepositoryWorkspace(base_clone) as ws:
        ws.apply_patch(patch)
        assert not (ws.path / "old.txt").exists()
        assert (ws.path / "renamed.txt").read_text(encoding="utf-8") == "line1\nline2\nline3\n"
        assert (ws.path / "café.txt").read_text(encoding="utf-8") == "coffee\n"
        assert (ws.path / "my dir" / "my file.txt").read_text(encoding="utf-8") == "spaced\n"


def test_real_git_diff_rejects_binary_and_mode_only_changes(tmp_path):
    """M13.4.2.4: Binary changes and mode-only changes fail patch capture explicitly."""
    # 1. Binary file change
    bin_repo = tmp_path / "bin_repo"
    bin_repo.mkdir()
    _git_run(bin_repo, "init", "-q")
    _git_run(bin_repo, "config", "user.email", "test@example.com")
    _git_run(bin_repo, "config", "user.name", "Test")
    (bin_repo / "data.bin").write_bytes(b"\x00\x01\x02\x03")
    _git_run(bin_repo, "add", "data.bin")
    _git_run(bin_repo, "commit", "-qm", "init")
    (bin_repo / "data.bin").write_bytes(b"\x00\xff\xfe\xfd")

    patch, err = asyncio.run(CodexAdapter._git_diff(bin_repo))
    assert patch is None
    assert err is not None and "Binary" in err

    # 2. Mode-only change (no content hunks)
    mode_repo = tmp_path / "mode_repo"
    mode_repo.mkdir()
    _git_run(mode_repo, "init", "-q")
    _git_run(mode_repo, "config", "core.autocrlf", "false")
    _git_run(mode_repo, "config", "user.email", "test@example.com")
    _git_run(mode_repo, "config", "user.name", "Test")
    script_path = mode_repo / "script.sh"
    script_path.write_bytes(b"#!/bin/sh\necho hi\n")
    _git_run(mode_repo, "add", "script.sh")
    _git_run(mode_repo, "commit", "-qm", "init")
    # On POSIX (core.filemode=true), git diff HEAD compares against the working
    # tree file mode, whereas Windows (core.filemode=false) reads the index mode.
    os.chmod(script_path, 0o755)
    _git_run(mode_repo, "update-index", "--chmod=+x", "script.sh")

    patch2, err2 = asyncio.run(CodexAdapter._git_diff(mode_repo))
    assert patch2 is None
    assert err2 is not None and "Mode-only" in err2


@pytest.mark.parametrize(
    "bad_diff",
    [
        b"diff --git a/a.txt b/b.txt\nrename from a.txt\nrename to b.txt\n",
        b"diff --git a/a.txt b/b.txt\ncopy from a.txt\ncopy to b.txt\n",
        (
            b"diff --git a/lnk b/lnk\nnew file mode 120000\n"
            b"--- /dev/null\n+++ b/lnk\n@@ -0,0 +1 @@\n+x\n"
        ),
        (
            b"diff --git a/sub b/sub\nnew file mode 160000\n"
            b"--- /dev/null\n+++ b/sub\n@@ -0,0 +1 @@\n+x\n"
        ),
        b"diff --git malformed_header\n",
        (
            b"diff --git a/../escape.py b/../escape.py\n"
            b"--- a/../escape.py\n+++ b/../escape.py\n@@ -1 +1 @@\n-a\n+b\n"
        ),
    ],
)
def test_git_diff_rejects_unsupported_modes_copy_and_malformed_headers(
    tmp_path, monkeypatch, bad_diff: bytes
):
    async def fake_git_cmd(args, workspace, *, timeout=30.0):
        if "diff" in args:
            return bad_diff, b"", 0
        if "ls-files" in args:
            return b"", b"", 0
        return b"", b"", 0

    monkeypatch.setattr(CodexAdapter, "_git_command", staticmethod(fake_git_cmd))
    patch, err = asyncio.run(CodexAdapter._git_diff(tmp_path))
    assert patch is None
    assert err is not None


def test_git_diff_rejects_non_utf8_untracked_filename(tmp_path, monkeypatch):
    async def fake_git_cmd(args, workspace, *, timeout=30.0):
        if "ls-files" in args:
            return b"bad\xffname.py\0", b"", 0
        return b"", b"", 0

    monkeypatch.setattr(CodexAdapter, "_git_command", staticmethod(fake_git_cmd))
    patch, err = asyncio.run(CodexAdapter._git_diff(tmp_path))
    assert patch is None
    assert err is not None and "non-UTF-8" in err


def test_codex_rejects_redirected_last_message_and_sets_patch_redacted(tmp_path, monkeypatch):
    """FS-10/11: Redirected last-message link fails closed; redacted patch sets flag."""
    import repoforge.agents.codex as codex_module

    workspace = tmp_path / "ws"
    workspace.mkdir()
    secret_target = tmp_path / "host_secret.txt"
    secret_target.write_text("TOP_SECRET_VALUE", encoding="utf-8")

    # 1. Normal execution with last-message.txt + secret in patch sets patch_redacted=True.
    async def fake_git_root(_ws):
        return workspace.resolve()

    async def fake_git_diff(_ws, *, baseline_commit=None):
        return (
            "diff --git a/app.py b/app.py\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -1 +1 @@\n"
            "-x = 1\n"
            "+OPENAI_API_KEY=sk-test-secret123456\n",
            None,
        )

    monkeypatch.setattr(CodexAdapter, "_git_root", staticmethod(fake_git_root))
    monkeypatch.setattr(CodexAdapter, "_git_diff", staticmethod(fake_git_diff))

    async def fake_exec(*args, **kwargs):
        msg_flag_idx = list(args).index("--output-last-message")
        msg_path = Path(args[msg_flag_idx + 1])
        msg_path.write_text("Done summary.", encoding="utf-8")
        return _Process(stdout=b'{"type":"turn.completed"}\n')

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert result.status is AgentExecutionStatus.SUCCEEDED
    assert "Done summary." in result.stdout
    assert result.patch is not None and "[REDACTED]" in result.patch
    assert result.patch_redacted is True

    # 2. Redirected last-message.txt (symlink/junction) fails closed without reading secret.
    real_check = codex_module.is_symlink_or_junction

    def fake_link_check(path: Path) -> bool:
        if path.name == "last-message.txt":
            return True
        return real_check(path)

    monkeypatch.setattr(codex_module, "is_symlink_or_junction", fake_link_check)
    bad_result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert bad_result.status is AgentExecutionStatus.FAILED
    assert bad_result.error_type == "UnsafeTempFileError"
    assert "TOP_SECRET_VALUE" not in bad_result.stdout

    # 3. MalformedOutput with a secret-containing diff still sets patch_redacted=True.
    monkeypatch.setattr(codex_module, "is_symlink_or_junction", real_check)

    async def fake_malformed_exec(*args, **kwargs):
        return _Process(stdout=b"not valid jsonl\n")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_malformed_exec)
    malformed_result = asyncio.run(CodexAdapter().run(_input(workspace)))
    assert malformed_result.status is AgentExecutionStatus.FAILED
    assert malformed_result.error_type == "MalformedOutput"
    assert malformed_result.patch is not None and "[REDACTED]" in malformed_result.patch
    assert malformed_result.patch_redacted is True
