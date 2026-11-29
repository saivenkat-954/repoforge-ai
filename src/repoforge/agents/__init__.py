"""Provider-neutral coding agent integration contracts."""

from repoforge.agents.adapter import AgentAdapter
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
    "AgentExecutionStatus",
    "AgentInput",
    "AgentResult",
    "InvalidPatchError",
    "InvalidRepositoryError",
    "RepositoryWorkspace",
    "WorkspaceCleanupError",
    "WorkspaceError",
]
