import asyncio
from pathlib import Path

from repoforge.agents import AgentExecutionStatus, AgentInput, CodexAdapter, build_prompt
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


def _mock_exec(monkeypatch, result=None, *, missing=False):
    calls = []

    async def fake_exec(*args, **kwargs):
        calls.append((args, kwargs))
        if args[0] == "git":
            if args[1] == "rev-parse":
                return _Process(stdout=str(kwargs["cwd"]).encode())
            if args[1] == "ls-files":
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
