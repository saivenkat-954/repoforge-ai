"""Common interface implemented by provider-specific coding agent adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable

from repoforge.agents.models import AgentInput, AgentResult


class AgentAdapter(ABC):
    """Run a coding agent against the supplied repository workspace."""

    @abstractmethod
    def run(self, agent_input: AgentInput) -> Awaitable[AgentResult]:
        """Execute the agent asynchronously and return its result."""
