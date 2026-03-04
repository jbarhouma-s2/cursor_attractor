"""Base handler interface."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..models import Context, Graph, Node, Outcome


class Handler:
    """Base class for all node handlers."""

    def execute(
        self,
        node: "Node",
        context: "Context",
        graph: "Graph",
        logs_root: Path,
    ) -> "Outcome":
        raise NotImplementedError
