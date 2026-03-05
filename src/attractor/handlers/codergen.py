"""Codergen handler - LLM task handler that delegates to a CodergenBackend."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional, TYPE_CHECKING, Union

from .base import Handler
from ..models import Outcome, StageStatus

if TYPE_CHECKING:
    from ..models import Context, Graph, Node


class CodergenHandler(Handler):
    """LLM task handler. Uses a CodergenBackend to call an LLM.

    The backend can be any object implementing:
        run(node, prompt, context) -> str | Outcome

    When backend is None, the handler operates in simulation mode.
    """

    def __init__(self, backend: Any = None) -> None:
        self.backend = backend

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        # 1. Build prompt
        prompt = node.prompt or node.label
        prompt = _expand_variables(prompt, graph, context)

        # 2. Write prompt to logs
        stage_dir = logs_root / node.id
        stage_dir.mkdir(parents=True, exist_ok=True)
        (stage_dir / "prompt.md").write_text(prompt, encoding="utf-8")

        # Remove any status.json left over from a previous pass through this
        # node so the post-execution check below only sees a freshly written one.
        status_path = stage_dir / "status.json"
        if status_path.exists():
            status_path.unlink()

        # 3. Call LLM backend
        if self.backend is not None:
            try:
                result = self.backend.run(node, prompt, context)
                if isinstance(result, Outcome):
                    _write_status(stage_dir, result)
                    return result
                response_text = str(result)
            except Exception as exc:
                outcome = Outcome(status=StageStatus.FAIL, failure_reason=str(exc))
                _write_status(stage_dir, outcome)
                return outcome
        else:
            response_text = f"[Simulated] Response for stage: {node.id}"

        # 4. Write response to logs
        (stage_dir / "response.md").write_text(response_text, encoding="utf-8")

        # 5. Check for auto_status override from status.json written by the backend
        if status_path.exists():
            try:
                data = json.loads(status_path.read_text(encoding="utf-8"))
                outcome = Outcome.from_dict(data)
                return outcome
            except Exception:
                pass

        # 6. Build and write outcome
        outcome = Outcome(
            status=StageStatus.SUCCESS,
            notes=f"Stage completed: {node.id}",
            context_updates={
                "last_stage": node.id,
                "last_response": response_text[:200],
            },
            response_text=response_text,
        )
        _write_status(stage_dir, outcome)
        return outcome


def _expand_variables(text: str, graph: "Graph", context: "Context") -> str:
    """Expand $goal and context variables in prompt text."""
    result = text
    if "$goal" in result:
        result = result.replace("$goal", graph.goal or "")
    # Expand all context keys as $key variables (longest keys first to avoid
    # partial matches, e.g. $foo.bar before $foo)
    for key, val in sorted(context.snapshot().items(), key=lambda kv: -len(kv[0])):
        placeholder = f"${key}"
        if placeholder in result:
            result = result.replace(placeholder, str(val))
    return result


def _write_status(stage_dir: Path, outcome: Outcome) -> None:
    """Write the outcome to status.json in the stage directory."""
    stage_dir.mkdir(parents=True, exist_ok=True)
    status_path = stage_dir / "status.json"
    status_path.write_text(
        json.dumps(outcome.to_dict(), indent=2),
        encoding="utf-8",
    )
