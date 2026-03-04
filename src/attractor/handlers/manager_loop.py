"""Manager loop handler - supervises a child pipeline."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Optional, TYPE_CHECKING

from .base import Handler
from ..models import Outcome, StageStatus
from ..handlers.tool import _parse_duration_to_seconds

if TYPE_CHECKING:
    from ..models import Context, Graph, Node


class ManagerLoopHandler(Handler):
    """Orchestrates sprint-based iteration by supervising a child pipeline.

    Reads child pipeline status from the filesystem (context files written
    by the child pipeline's checkpoint) and optionally steers the child
    by injecting instructions into the child's active stage directory.
    """

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        child_dotfile = graph.attrs.get("stack.child_dotfile", "")
        poll_interval_str = node.attrs.get("manager.poll_interval", "45s")
        poll_interval = _parse_duration_to_seconds(poll_interval_str) or 45.0
        max_cycles = int(node.attrs.get("manager.max_cycles", 1000))
        stop_condition = node.attrs.get("manager.stop_condition", "")
        actions_str = node.attrs.get("manager.actions", "observe,wait")
        actions = [a.strip() for a in actions_str.split(",")]

        child_workdir = graph.attrs.get("stack.child_workdir", "")
        child_process: Optional[subprocess.Popen] = None

        # Auto-start child pipeline if configured
        autostart = str(node.attrs.get("stack.child_autostart", "true")).lower() == "true"
        if autostart and child_dotfile:
            try:
                import sys
                cmd = [sys.executable, "-m", "attractor.cli", "run", child_dotfile]
                if child_workdir:
                    child_process = subprocess.Popen(
                        cmd, cwd=child_workdir, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                    )
                else:
                    child_process = subprocess.Popen(
                        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                    )
                context.set("stack.child.pid", str(child_process.pid))
            except Exception as exc:
                return Outcome(
                    status=StageStatus.FAIL,
                    failure_reason=f"Failed to start child pipeline: {exc}",
                )

        # Observation loop
        for cycle in range(1, max_cycles + 1):
            if "observe" in actions:
                _ingest_child_telemetry(context, child_process, logs_root / node.id / "child")

            child_status = context.get_string("context.stack.child.status")
            if child_status in ("completed", "failed"):
                child_outcome = context.get_string("context.stack.child.outcome")
                if child_outcome == "success":
                    return Outcome(status=StageStatus.SUCCESS, notes="Child pipeline completed successfully")
                if child_status == "failed":
                    return Outcome(status=StageStatus.FAIL, failure_reason="Child pipeline failed")

            # Evaluate stop condition
            if stop_condition:
                from ..conditions import evaluate_condition
                dummy_outcome = Outcome(status=StageStatus.SUCCESS)
                if evaluate_condition(stop_condition, dummy_outcome, context):
                    return Outcome(status=StageStatus.SUCCESS, notes="Stop condition satisfied")

            if "wait" in actions:
                time.sleep(poll_interval)

        return Outcome(status=StageStatus.FAIL, failure_reason="Manager loop max cycles exceeded")


def _ingest_child_telemetry(
    context: "Context",
    child_process: Optional[subprocess.Popen],
    child_logs: Path,
) -> None:
    """Ingest telemetry from a running child pipeline."""
    if child_process is not None:
        poll = child_process.poll()
        if poll is not None:
            context.set("context.stack.child.status", "completed" if poll == 0 else "failed")
            context.set("context.stack.child.outcome", "success" if poll == 0 else "fail")
            return

    # Try to read child checkpoint if available
    checkpoint_path = child_logs / "checkpoint.json"
    if checkpoint_path.exists():
        try:
            import json
            data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            context.set("context.stack.child.current_node", data.get("current_node", ""))
            context.set("context.stack.child.completed_nodes", data.get("completed_nodes", []))
        except Exception:
            pass
