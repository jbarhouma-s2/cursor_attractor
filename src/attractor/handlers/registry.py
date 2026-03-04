"""Handler registry and resolution."""

from __future__ import annotations

from typing import Any, Dict, Optional, TYPE_CHECKING

from .base import Handler
from ..validator import SHAPE_TO_TYPE

if TYPE_CHECKING:
    from ..models import Node


class HandlerRegistry:
    """Maps type strings to handler instances."""

    def __init__(self, default_handler: Optional[Handler] = None) -> None:
        self._handlers: Dict[str, Handler] = {}
        self._default_handler = default_handler

    def register(self, type_string: str, handler: Handler) -> None:
        self._handlers[type_string] = handler

    def set_default(self, handler: Handler) -> None:
        self._default_handler = handler

    def resolve(self, node: "Node") -> Handler:
        # 1. Explicit type attribute
        if node.type and node.type in self._handlers:
            return self._handlers[node.type]

        # 2. Shape-based resolution
        handler_type = SHAPE_TO_TYPE.get(node.shape)
        if handler_type and handler_type in self._handlers:
            return self._handlers[handler_type]

        # 3. Default handler
        if self._default_handler is not None:
            return self._default_handler

        raise KeyError(
            f"No handler found for node '{node.id}' "
            f"(type={node.type!r}, shape={node.shape!r})"
        )


def build_default_registry(
    backend: Any = None,
    interviewer: Any = None,
) -> HandlerRegistry:
    """Build a registry with all standard handlers pre-registered."""
    from .start import StartHandler
    from .exit import ExitHandler
    from .codergen import CodergenHandler
    from .conditional import ConditionalHandler
    from .wait_human import WaitForHumanHandler
    from .parallel import ParallelHandler, FanInHandler
    from .tool import ToolHandler
    from .manager_loop import ManagerLoopHandler

    codergen = CodergenHandler(backend=backend)
    wait_human = WaitForHumanHandler(interviewer=interviewer)

    registry = HandlerRegistry(default_handler=codergen)
    registry.register("start", StartHandler())
    registry.register("exit", ExitHandler())
    registry.register("codergen", codergen)
    registry.register("conditional", ConditionalHandler())
    registry.register("wait.human", wait_human)
    registry.register("parallel", ParallelHandler())
    registry.register("parallel.fan_in", FanInHandler())
    registry.register("tool", ToolHandler())
    registry.register("stack.manager_loop", ManagerLoopHandler())
    return registry
