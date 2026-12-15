"""Agent base class: a named tool scope enforced at call time, with an audit span per tool."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, ClassVar, Iterator

from app.audit import audit_span


class ToolScopeError(PermissionError):
    """An agent tried to use a tool outside its declared scope."""


class Agent:
    name: ClassVar[str]
    tools: ClassVar[frozenset[str]]

    @contextmanager
    def use_tool(self, tool: str, *, case_id: str, actor: str, **attrs: Any) -> Iterator[Any]:
        """Open the audit span for ``tool``; refuse (and audit the refusal) if out of scope."""
        if tool not in self.tools:
            with audit_span("tool.denied", case_id=case_id, actor=actor, agent=self.name, tool=tool):
                pass
            raise ToolScopeError(f"{self.name} may not use tool '{tool}'")
        with audit_span(f"tool.{tool}", case_id=case_id, actor=actor, agent=self.name, **attrs) as span:
            yield span
