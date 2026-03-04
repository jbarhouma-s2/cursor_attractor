"""Exit node handler (no-op)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .base import Handler
from ..models import Outcome, StageStatus

if TYPE_CHECKING:
    from ..models import Context, Graph, Node


class ExitHandler(Handler):
    """No-op handler for pipeline exit point. Goal gate checks are in the engine."""

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        return Outcome(status=StageStatus.SUCCESS, notes="Pipeline exit reached")
