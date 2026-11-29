"""Provider-neutral coding agent integration contracts."""

from repoforge.agents.adapter import AgentAdapter
from repoforge.agents.codex import CodexAdapter, build_prompt
from repoforge.agents.models import AgentExecutionStatus, AgentInput, AgentResult
from repoforge.agents.workspace import (
    InvalidPatchError,
    InvalidRepositoryError,
    RepositoryWorkspace,
    WorkspaceCleanupError,
    WorkspaceError,
)

__all__ = [
    "AgentAdapter",
    "CodexAdapter",
    "AgentExecutionStatus",
    "AgentInput",
    "AgentResult",
    "InvalidPatchError",
    "InvalidRepositoryError",
    "RepositoryWorkspace",
    "WorkspaceCleanupError",
    "WorkspaceError",
    "build_prompt",
]
