"""Attractor CLI entry point."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional


def render_stage_response(event: "Event") -> str:
    """Render a STAGE_RESPONSE event as a bordered text block.

    Returns the formatted string (including trailing newline).
    """
    name = event.data.get("name", "")
    response = event.data.get("response_text", "")
    header = f"┌─ Response from: {name} "
    lines = [
        header + "─" * max(0, 62 - len(header)),
        response,
        "└" + "─" * 61,
    ]
    return "\n".join(lines)


def _is_non_empty_goal(value: Optional[str]) -> bool:
    """Return True when a goal string has non-whitespace content."""
    return bool(value and str(value).strip())


def _goal_from_resume_checkpoint(resume_from: Optional[Path]) -> str:
    """Read graph.goal from checkpoint context when resuming."""
    if not resume_from or not resume_from.exists():
        return ""

    try:
        from .models import Checkpoint

        checkpoint = Checkpoint.load(resume_from)
        goal = checkpoint.context_values.get("graph.goal", "")
        return str(goal) if goal is not None else ""
    except Exception:
        # Resume should still proceed even if checkpoint goal parsing fails.
        return ""


def _prompt_for_goal(max_attempts: int = 3) -> str:
    """Prompt the user for a non-empty goal, retrying up to max_attempts."""
    for attempt in range(1, max_attempts + 1):
        try:
            goal = input("What feature do you want to build? ")
        except EOFError:
            goal = ""

        if _is_non_empty_goal(goal):
            return goal

        if attempt < max_attempts:
            print("Error: Goal cannot be empty. Please enter a non-empty goal.")

    return ""


def cmd_run(args: argparse.Namespace) -> int:
    """Run a DOT pipeline file."""
    from .transforms import VariableExpansionTransform, prepare_pipeline
    from .validator import Severity, ValidationError
    from .engine import RunConfig, run_pipeline
    from .handlers.registry import build_default_registry
    from .models import Context, StageStatus
    from .events import Event

    dot_file = Path(args.dot_file)
    if not dot_file.exists():
        print(f"Error: File not found: {dot_file}", file=sys.stderr)
        return 1

    source = dot_file.read_text(encoding="utf-8")

    # Parse and transform
    try:
        graph, diagnostics = prepare_pipeline(source)
    except Exception as exc:
        print(f"Error: Failed to parse pipeline: {exc}", file=sys.stderr)
        return 1

    # Print diagnostics
    for d in diagnostics:
        prefix = "WARNING" if d.severity == Severity.WARNING else "INFO"
        if d.severity == Severity.ERROR:
            print(f"ERROR: {d.message}", file=sys.stderr)
        elif args.verbose:
            print(f"{prefix}: {d.message}")

    errors = [d for d in diagnostics if d.severity == Severity.ERROR]
    if errors:
        print(f"\nPipeline has {len(errors)} error(s). Aborting.", file=sys.stderr)
        return 1

    resume_from = Path(args.resume) if args.resume else None

    resume_goal = _goal_from_resume_checkpoint(resume_from)
    cli_goal = args.goal if _is_non_empty_goal(args.goal) else ""
    graph_goal = graph.goal if _is_non_empty_goal(graph.goal) else ""

    if _is_non_empty_goal(resume_goal):
        graph.attrs["goal"] = resume_goal
    elif _is_non_empty_goal(cli_goal):
        graph.attrs["goal"] = cli_goal
    elif _is_non_empty_goal(graph_goal):
        graph.attrs["goal"] = graph_goal
    else:
        if args.auto_approve:
            print(
                "Error: No goal specified. Use --goal to provide one in auto-approve mode.",
                file=sys.stderr,
            )
            return 1
        prompted_goal = _prompt_for_goal()
        if not _is_non_empty_goal(prompted_goal):
            print("Error: No goal specified.", file=sys.stderr)
            return 1
        graph.attrs["goal"] = prompted_goal

    # Goal can come from resume context, --goal, DOT, or prompt. Re-apply variable
    # expansion so node prompts/labels always match the final graph goal value.
    graph = VariableExpansionTransform().apply(graph)

    # Configure backend
    from .backends.cursor_cli import CursorCLIBackend, SimulationBackend

    if args.simulate:
        backend = SimulationBackend()
        print("[Simulation mode] No LLM calls will be made.")
    else:
        backend_kwargs = {}
        if args.model:
            backend_kwargs["model"] = args.model
        if args.workspace:
            backend_kwargs["workspace"] = args.workspace
        backend = CursorCLIBackend(**backend_kwargs)

        if not backend.check_available():
            print(
                "Warning: Cursor CLI ('agent') not found.\n"
                "Install it with: curl https://cursor.com/install -fsS | bash\n"
                "Or use --simulate for simulation mode.",
                file=sys.stderr,
            )
            if not args.force:
                return 1

    # Configure interviewer
    from .interviewer import AutoApproveInterviewer, ConsoleInterviewer

    if args.auto_approve:
        interviewer = AutoApproveInterviewer()
    else:
        interviewer = ConsoleInterviewer()

    registry = build_default_registry(backend=backend, interviewer=interviewer)

    # Configure run
    logs_root = Path(args.logs_dir) if args.logs_dir else None

    config = RunConfig(
        logs_root=logs_root,
        run_id=args.run_id,
        resume_from=resume_from,
    )

    context = Context()

    # Set up event handler
    def on_event(event: Event) -> None:
        if event.type.value == "stage_response":
            print(render_stage_response(event))
            return

        if args.verbose or args.events:
            print(f"  [{event.type.value}] {event.data}")
        elif event.type.value in ("stage_started", "stage_completed", "stage_failed"):
            name = event.data.get("name", "")
            if event.type.value == "stage_started":
                print(f"  -> Running: {name}")
            elif event.type.value == "stage_completed":
                dur = event.data.get("duration", 0)
                print(f"  ✓ Completed: {name} ({dur:.1f}s)")
            elif event.type.value == "stage_failed":
                err = event.data.get("error", "")
                print(f"  ✗ Failed: {name}: {err}")

    print(f"\nRunning pipeline: {graph.label}")
    if graph.goal:
        print(f"Goal: {graph.goal}")
    print()

    outcome = run_pipeline(
        graph=graph,
        context=context,
        registry=registry,
        config=config,
        on_event=on_event,
    )

    print()
    if outcome.status == StageStatus.SUCCESS:
        print(f"✓ Pipeline completed successfully")
        if outcome.notes:
            print(f"  Notes: {outcome.notes}")
        return 0
    elif outcome.status == StageStatus.PARTIAL_SUCCESS:
        print(f"⚠ Pipeline completed with partial success")
        return 0
    else:
        print(f"✗ Pipeline failed: {outcome.failure_reason}", file=sys.stderr)
        return 1


def cmd_validate(args: argparse.Namespace) -> int:
    """Validate a DOT pipeline file without running it."""
    from .transforms import prepare_pipeline
    from .validator import Severity

    dot_file = Path(args.dot_file)
    if not dot_file.exists():
        print(f"Error: File not found: {dot_file}", file=sys.stderr)
        return 1

    source = dot_file.read_text(encoding="utf-8")

    try:
        graph, diagnostics = prepare_pipeline(source)
    except Exception as exc:
        print(f"Parse error: {exc}", file=sys.stderr)
        return 1

    errors = [d for d in diagnostics if d.severity == Severity.ERROR]
    warnings = [d for d in diagnostics if d.severity == Severity.WARNING]

    for d in errors:
        print(f"ERROR:   {d.rule}: {d.message}")
        if d.node_id:
            print(f"         node: {d.node_id}")
        if d.fix:
            print(f"         fix: {d.fix}")

    for d in warnings:
        print(f"WARNING: {d.rule}: {d.message}")
        if d.node_id:
            print(f"         node: {d.node_id}")

    if not diagnostics:
        print(f"✓ {dot_file}: Valid ({len(graph.nodes)} nodes, {len(graph.edges)} edges)")
        return 0
    elif not errors:
        print(f"\n✓ {dot_file}: Valid with {len(warnings)} warning(s)")
        return 0
    else:
        print(f"\n✗ {dot_file}: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1


def cmd_serve(args: argparse.Namespace) -> int:
    """Start the HTTP server."""
    from .server import serve
    serve(host=args.host, port=args.port, debug=args.debug)
    return 0


def cmd_lint(args: argparse.Namespace) -> int:
    """Alias for validate."""
    return cmd_validate(args)


def cmd_render(args: argparse.Namespace) -> int:
    """Render a DOT pipeline file to PNG (or other format) using Graphviz."""
    import shutil
    import subprocess

    dot_file = Path(args.dot_file)
    if not dot_file.exists():
        print(f"Error: File not found: {dot_file}", file=sys.stderr)
        return 1

    if not shutil.which("dot"):
        print(
            "Error: Graphviz 'dot' command not found.\n"
            "Install it with:\n"
            "  sudo apt install graphviz    # Debian/Ubuntu\n"
            "  brew install graphviz        # macOS",
            file=sys.stderr,
        )
        return 1

    fmt = args.format
    if args.output:
        out_path = Path(args.output)
    else:
        out_path = dot_file.with_suffix(f".{fmt}")

    result = subprocess.run(
        ["dot", f"-T{fmt}", str(dot_file), "-o", str(out_path)],
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        print(f"Error: Graphviz failed:\n{result.stderr}", file=sys.stderr)
        return 1

    print(f"Rendered: {out_path}")

    if args.open:
        import shlex
        opener = "xdg-open"
        if not shutil.which(opener):
            opener = "open"  # macOS fallback
        subprocess.Popen([opener, str(out_path)])

    return 0


def cmd_show(args: argparse.Namespace) -> int:
    """Show parsed graph structure."""
    from .transforms import prepare_pipeline

    dot_file = Path(args.dot_file)
    if not dot_file.exists():
        print(f"Error: File not found: {dot_file}", file=sys.stderr)
        return 1

    source = dot_file.read_text(encoding="utf-8")

    try:
        graph, _ = prepare_pipeline(source)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Graph: {graph.id}")
    print(f"  Label: {graph.label}")
    print(f"  Goal: {graph.goal}")
    print(f"  Nodes ({len(graph.nodes)}):")
    for node in graph.nodes.values():
        from .validator import SHAPE_TO_TYPE
        handler = node.type or SHAPE_TO_TYPE.get(node.shape, "codergen")
        extra = ""
        if node.goal_gate:
            extra += " [goal_gate]"
        if node.max_retries:
            extra += f" [retries={node.max_retries}]"
        print(f"    {node.id}: {node.label} ({handler}){extra}")
    print(f"  Edges ({len(graph.edges)}):")
    for edge in graph.edges:
        label = f" [{edge.label}]" if edge.label else ""
        cond = f" if ({edge.condition})" if edge.condition else ""
        print(f"    {edge.from_node} -> {edge.to_node}{label}{cond}")

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="attractor",
        description="Attractor: DOT-based pipeline runner for multi-stage AI workflows",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # run
    run_parser = subparsers.add_parser("run", help="Execute a pipeline DOT file")
    run_parser.add_argument("dot_file", help="Path to the pipeline .dot file")
    run_parser.add_argument("--simulate", "-s", action="store_true",
                            help="Run in simulation mode (no LLM calls)")
    run_parser.add_argument("--model", "-m", help="LLM model to use")
    run_parser.add_argument("--workspace", "-w", help="Working directory for the agent")
    run_parser.add_argument("--logs-dir", dest="logs_dir", help="Directory for run logs")
    run_parser.add_argument("--run-id", dest="run_id", help="Custom run ID")
    run_parser.add_argument("--resume", help="Path to checkpoint.json to resume from")
    run_parser.add_argument("--auto-approve", dest="auto_approve", action="store_true",
                            help="Auto-approve all human gates")
    run_parser.add_argument("--goal", help="Override pipeline goal for this run")
    run_parser.add_argument("--force", action="store_true",
                            help="Continue even if Cursor CLI is not found")
    run_parser.add_argument("--verbose", "-v", action="store_true",
                            help="Show all events")
    run_parser.add_argument("--events", "-e", action="store_true",
                            help="Show event stream")
    run_parser.set_defaults(func=cmd_run)

    # validate / lint
    validate_parser = subparsers.add_parser("validate", help="Validate a pipeline DOT file")
    validate_parser.add_argument("dot_file", help="Path to the .dot file")
    validate_parser.set_defaults(func=cmd_validate)

    lint_parser = subparsers.add_parser("lint", help="Alias for validate")
    lint_parser.add_argument("dot_file", help="Path to the .dot file")
    lint_parser.set_defaults(func=cmd_lint)

    # render
    render_parser = subparsers.add_parser("render", help="Render pipeline to PNG/SVG using Graphviz")
    render_parser.add_argument("dot_file", help="Path to the .dot file")
    render_parser.add_argument("--format", "-f", default="png",
                               choices=["png", "svg", "pdf", "jpg"],
                               help="Output format (default: png)")
    render_parser.add_argument("--output", "-o", help="Output file path (default: <input>.<format>)")
    render_parser.add_argument("--open", action="store_true",
                               help="Open the rendered image after creating it")
    render_parser.set_defaults(func=cmd_render)

    # show
    show_parser = subparsers.add_parser("show", help="Show parsed graph structure")
    show_parser.add_argument("dot_file", help="Path to the .dot file")
    show_parser.set_defaults(func=cmd_show)

    # serve
    serve_parser = subparsers.add_parser("serve", help="Start HTTP API server")
    serve_parser.add_argument("--host", default="127.0.0.1", help="Host to bind to")
    serve_parser.add_argument("--port", "-p", type=int, default=8080, help="Port to listen on")
    serve_parser.add_argument("--debug", action="store_true", help="Enable Flask debug mode")
    serve_parser.set_defaults(func=cmd_serve)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
