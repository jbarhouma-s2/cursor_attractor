"""Tool handler - executes external commands."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional, TYPE_CHECKING

from .base import Handler
from ..models import Outcome, StageStatus

if TYPE_CHECKING:
    from ..models import Context, Graph, Node


def _parse_duration_to_seconds(duration_str: Optional[str]) -> Optional[float]:
    """Convert a duration string like '30s', '5m', '2h' to seconds."""
    if not duration_str:
        return None
    duration_str = str(duration_str).strip()
    units = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
    for suffix, multiplier in sorted(units.items(), key=lambda x: -len(x[0])):
        if duration_str.endswith(suffix):
            try:
                return float(duration_str[:-len(suffix)]) * multiplier
            except ValueError:
                return None
    try:
        return float(duration_str)
    except ValueError:
        return None


class ToolHandler(Handler):
    """Executes an external tool (shell command) configured via node attributes."""

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        command = node.attrs.get("tool_command", "")
        if not command:
            return Outcome(status=StageStatus.FAIL, failure_reason="No tool_command specified")

        # Expand variables in command
        command = command.replace("$goal", graph.goal or "")
        for key, val in context.snapshot().items():
            command = command.replace(f"${key}", str(val))

        timeout = _parse_duration_to_seconds(node.timeout)

        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
            )

            # Write output to logs
            stage_dir = logs_root / node.id
            stage_dir.mkdir(parents=True, exist_ok=True)
            (stage_dir / "stdout.txt").write_text(result.stdout, encoding="utf-8")
            if result.stderr:
                (stage_dir / "stderr.txt").write_text(result.stderr, encoding="utf-8")

            if result.returncode == 0:
                return Outcome(
                    status=StageStatus.SUCCESS,
                    context_updates={"tool.output": result.stdout[:2000]},
                    notes=f"Tool completed: {command[:100]}",
                )
            else:
                return Outcome(
                    status=StageStatus.FAIL,
                    failure_reason=(
                        f"Tool exited with code {result.returncode}: "
                        f"{result.stderr[:200] or result.stdout[:200]}"
                    ),
                )

        except subprocess.TimeoutExpired:
            return Outcome(
                status=StageStatus.FAIL,
                failure_reason=f"Tool timed out after {timeout}s: {command[:100]}",
            )
        except Exception as exc:
            return Outcome(status=StageStatus.FAIL, failure_reason=str(exc))
