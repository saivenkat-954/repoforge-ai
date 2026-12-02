import asyncio
import inspect
from pathlib import Path

import pytest
from pydantic import ValidationError

from repoforge.agents import AgentAdapter, AgentExecutionStatus, AgentInput, AgentResult
from repoforge.task_generation.schemas import CodingTask


def _task() -> CodingTask:
    return CodingTask(
        task_id="RF-AGENT001",
        title="Validate payload before processing",
        description="Validate an incoming payload before the service processes it.",
        difficulty="medium",
        relevant_files=["src/app.py"],
        requirements=["Reject empty payloads before processing."],
        acceptance_criteria=[
            {"description": "Empty payloads raise a validation error."},
            {"description": "Valid payloads continue through processing."},
        ],
        test_scenarios=[
            "Submit an empty payload and assert a validation error.",
            "Submit a valid payload and assert processing succeeds.",
        ],
    )


def test_agent_input_accepts_coding_task_and_workspace_path():
    task = _task()
    agent_input = AgentInput(
        task=task,
        workspace_path=Path("/tmp/repoforge-workspace"),
        run_id="run-123",
    )

    assert agent_input.task.task_id == "RF-AGENT001"
    assert agent_input.task is not task
    assert agent_input.workspace_path == Path("/tmp/repoforge-workspace")
    assert agent_input.run_id == "run-123"


def test_agent_input_isolates_task_mutations_from_original():
    task = _task()
    agent_input = AgentInput(task=task, workspace_path=Path("workspace"), run_id="run-copy")

    agent_input.task.requirements.append("Adapter-local change.")

    assert "Adapter-local change." not in task.requirements


def test_agent_input_rejects_task_mutated_into_invalid_state():
    task = _task()
    task.title = "invalid"

    with pytest.raises(ValidationError):
        AgentInput(task=task, workspace_path=Path("workspace"), run_id="run-invalid")


@pytest.mark.parametrize("run_id", ["", "   "])
def test_agent_input_rejects_empty_run_identifier(run_id: str):
    with pytest.raises(ValidationError):
        AgentInput(task=_task(), workspace_path=Path("workspace"), run_id=run_id)


def test_agent_result_carries_patch_logs_duration_and_error_information():
    result = AgentResult(
        status=AgentExecutionStatus.FAILED,
        patch="diff --git a/src/app.py b/src/app.py",
        stdout="agent started",
        stderr="agent stopped",
        duration_seconds=1.25,
        error_message="Provider process exited unsuccessfully.",
        error_type="ProcessError",
    )

    assert result.status is AgentExecutionStatus.FAILED
    assert result.patch.startswith("diff --git")
    assert result.stdout == "agent started"
    assert result.stderr == "agent stopped"
    assert result.duration_seconds == 1.25
    assert result.error_type == "ProcessError"


def test_agent_result_rejects_negative_duration():
    with pytest.raises(ValidationError):
        AgentResult(status=AgentExecutionStatus.SUCCEEDED, duration_seconds=-0.1)


@pytest.mark.parametrize("duration", [float("nan"), float("inf"), float("-inf")])
def test_agent_result_rejects_non_finite_duration(duration: float):
    with pytest.raises(ValidationError):
        AgentResult(status=AgentExecutionStatus.SUCCEEDED, duration_seconds=duration)


def test_agent_result_requires_error_information_for_failed_status():
    with pytest.raises(ValidationError, match="must include error information"):
        AgentResult(status=AgentExecutionStatus.FAILED)


def test_agent_result_rejects_error_information_for_successful_status():
    with pytest.raises(ValidationError, match="cannot contain error details"):
        AgentResult(status=AgentExecutionStatus.SUCCEEDED, error_message="unexpected error")


@pytest.mark.parametrize(
    ("status", "error_message", "error_type"),
    [
        (AgentExecutionStatus.TIMED_OUT, "Execution deadline exceeded.", "TimeoutError"),
        (
            AgentExecutionStatus.CANCELLED,
            "Execution was cancelled by the caller.",
            "CancelledError",
        ),
    ],
)
def test_timeout_and_cancellation_may_include_explanatory_error(
    status: AgentExecutionStatus,
    error_message: str,
    error_type: str,
):
    result = AgentResult(status=status, error_message=error_message, error_type=error_type)

    assert result.status is status
    assert result.error_message == error_message
    assert result.error_type == error_type


def test_patch_is_documented_and_retained_as_raw_untrusted_text():
    raw_patch = "not parsed as a diff; ../outside is untrusted input"
    result = AgentResult(status=AgentExecutionStatus.SUCCEEDED, patch=raw_patch)

    assert result.patch == raw_patch
    description = AgentResult.model_fields["patch"].description or ""
    assert "raw, untrusted" in description.lower()


def test_agent_adapter_defines_provider_neutral_run_contract():
    class ExampleAdapter(AgentAdapter):
        async def run(self, agent_input: AgentInput) -> AgentResult:
            return AgentResult(status=AgentExecutionStatus.SUCCEEDED, patch="")

    adapter = ExampleAdapter()
    agent_input = AgentInput(task=_task(), workspace_path=Path("workspace"), run_id="run-456")
    pending_result = adapter.run(agent_input)

    assert inspect.isawaitable(pending_result)
    result = asyncio.run(pending_result)
    assert result.status is AgentExecutionStatus.SUCCEEDED
