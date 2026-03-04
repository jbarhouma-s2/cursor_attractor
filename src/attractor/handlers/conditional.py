"""Conditional routing handler (pass-through; engine evaluates edge conditions)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .base import Handler
from ..models import Outcome, StageStatus

if TYPE_CHECKING:
    from ..models import Context, Graph, Node


class ConditionalHandler(Handler):
    """Pass-through handler for conditional routing nodes.

    The actual routing logic lives in the engine's edge selection algorithm.
    This handler simply returns SUCCESS so the engine can evaluate outgoing
    edge conditions against the current context.
    """

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        return Outcome(
            status=StageStatus.SUCCESS,
            notes=f"Conditional node evaluated: {node.id}",
        )
