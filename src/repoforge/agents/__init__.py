"""Provider-neutral coding agent integration contracts."""

from repoforge.agents.adapter import AgentAdapter
from repoforge.agents.models import AgentExecutionStatus, AgentInput, AgentResult

__all__ = ["AgentAdapter", "AgentExecutionStatus", "AgentInput", "AgentResult"]
