"""Cursor CLI backend for the Codergen handler.

All LLM calls are routed through the `agent` CLI from Cursor
(https://cursor.com/docs/cli/headless).

The backend invokes:
    agent -p --force [--model MODEL] "PROMPT"

and captures stdout as the response text. The Cursor CLI handles all
authentication, model selection, and tool execution internally.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from ..models import Context, Node, Outcome


CURSOR_AGENT_CMD = "agent"
CURSOR_AGENT_INSTALL_URL = "https://cursor.com/install"


def _find_agent_binary() -> Optional[str]:
    """Locate the Cursor agent CLI binary."""
    # Check PATH first
    found = shutil.which(CURSOR_AGENT_CMD)
    if found:
        return found

    # Common install location
    local_bin = Path.home() / ".local" / "bin" / CURSOR_AGENT_CMD
    if local_bin.exists():
        return str(local_bin)

    return None


class CursorCLINotFoundError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            f"Cursor CLI ('agent') not found.\n"
            f"Install it with:\n"
            f"  curl {CURSOR_AGENT_INSTALL_URL} -fsS | bash\n"
            f"Then ensure ~/.local/bin is in your PATH."
        )


class CursorCLIBackend:
    """CodergenBackend implementation that routes all LLM calls through Cursor CLI.

    Usage:
        backend = CursorCLIBackend()
        result = backend.run(node, prompt, context)

    The Cursor agent CLI (`agent`) must be installed and authenticated.
    Authentication is handled via `CURSOR_API_KEY` environment variable or
    by running `agent login` interactively.
    """

    def __init__(
        self,
        model: Optional[str] = None,
        force: bool = True,
        output_format: str = "text",
        extra_args: Optional[List[str]] = None,
        workspace: Optional[str] = None,
        timeout_seconds: int = 600,
        env: Optional[Dict[str, str]] = None,
        agent_binary: Optional[str] = None,
        trust: bool = True,
    ) -> None:
        """
        Args:
            model: Model to use (e.g. 'claude-4-5', 'gpt-4o'). If None, uses Cursor default.
            force: Pass --force to allow file modifications.
            output_format: 'text', 'json', or 'stream-json'.
            extra_args: Additional CLI arguments.
            workspace: Working directory for the agent. Defaults to cwd.
            timeout_seconds: Maximum execution time per call.
            env: Additional environment variables.
            agent_binary: Path to the `agent` binary. Auto-detected if None.
            trust: Pass --trust flag for headless mode.
        """
        self.model = model
        self.force = force
        self.output_format = output_format
        self.extra_args = extra_args or []
        self.workspace = workspace
        self.timeout_seconds = timeout_seconds
        self.env = env or {}
        self.trust = trust

        self._agent_binary = agent_binary or _find_agent_binary()

    def _get_agent_binary(self) -> str:
        if self._agent_binary and Path(self._agent_binary).exists():
            return self._agent_binary
        # Re-try discovery in case it was installed after init
        found = _find_agent_binary()
        if found:
            self._agent_binary = found
            return found
        raise CursorCLINotFoundError()

    def _build_cmd(self, prompt: str, node: "Node") -> List[str]:
        binary = self._get_agent_binary()
        cmd = [binary, "--print"]

        if self.force:
            cmd.append("--force")

        if self.trust:
            cmd.append("--trust")

        # Model override: node attribute > backend default
        model = node.llm_model or self.model
        if model:
            cmd.extend(["--model", model])

        if self.output_format and self.output_format != "text":
            cmd.extend(["--output-format", self.output_format])

        if self.workspace:
            cmd.extend(["--workspace", self.workspace])

        cmd.extend(self.extra_args)
        cmd.append(prompt)
        return cmd

    def run(self, node: "Node", prompt: str, context: "Context") -> Union[str, "Outcome"]:
        """Execute the prompt via Cursor CLI and return the response text.

        Returns:
            str: The agent's text response.

        Raises:
            RuntimeError: If the agent fails or is not found.
        """
        cmd = self._build_cmd(prompt, node)

        # Build environment
        run_env = dict(os.environ)
        run_env.update(self.env)

        # Pass API key if set in context
        api_key = context.get("cursor.api_key") or os.environ.get("CURSOR_API_KEY")
        if api_key:
            run_env["CURSOR_API_KEY"] = str(api_key)

        cwd = self.workspace or os.getcwd()

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                env=run_env,
                cwd=cwd,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                f"Cursor CLI timed out after {self.timeout_seconds}s for node '{node.id}'"
            )
        except FileNotFoundError:
            raise CursorCLINotFoundError()

        if result.returncode != 0:
            stderr = result.stderr.strip()
            stdout = result.stdout.strip()
            detail = stderr or stdout or "(no output)"
            raise RuntimeError(
                f"Cursor CLI exited with code {result.returncode} for node '{node.id}': {detail}"
            )

        output = result.stdout.strip()

        # If output_format is json, try to extract the result field
        if self.output_format == "json" and output:
            try:
                data = json.loads(output)
                if isinstance(data, dict):
                    return data.get("result", output)
            except json.JSONDecodeError:
                pass

        return output

    def check_available(self) -> bool:
        """Return True if the agent CLI is available."""
        try:
            binary = self._get_agent_binary()
            result = subprocess.run(
                [binary, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return result.returncode == 0
        except Exception:
            return False

    def __repr__(self) -> str:
        return (
            f"CursorCLIBackend(model={self.model!r}, "
            f"force={self.force}, "
            f"binary={self._agent_binary!r})"
        )


class SimulationBackend:
    """Simulation backend that returns canned responses without calling an LLM.

    Useful for testing pipeline structure without LLM calls.
    """

    def __init__(self, response_template: str = "[Simulated] Stage {node_id} completed.") -> None:
        self.response_template = response_template

    def run(self, node: "Node", prompt: str, context: "Context") -> str:
        return self.response_template.format(node_id=node.id, prompt=prompt[:100])
