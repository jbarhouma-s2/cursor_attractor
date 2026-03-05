"""Pipeline execution engine for Attractor.

Implements the core execution loop: parse -> validate -> initialize -> execute -> finalize.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

from .models import (
    Checkpoint,
    Context,
    Outcome,
    RetryPolicy,
    Severity,
    StageStatus,
)
from .events import (
    EventEmitter,
    emit_checkpoint_saved,
    emit_pipeline_completed,
    emit_pipeline_failed,
    emit_pipeline_started,
    emit_stage_completed,
    emit_stage_failed,
    emit_stage_response,
    emit_stage_retrying,
    emit_stage_started,
)

if TYPE_CHECKING:
    from .models import Edge, Graph, Node
    from .handlers.registry import HandlerRegistry


# ---------------------------------------------------------------------------
# Edge selection
# ---------------------------------------------------------------------------

def _normalize_label(label: str) -> str:
    """Normalize a label for comparison."""
    import re
    label = label.strip().lower()
    # Strip accelerator prefixes like [Y], Y), Y -
    patterns = [
        r"^\[[a-z0-9]\]\s+",
        r"^[a-z0-9]\)\s+",
        r"^[a-z0-9]\s+-\s+",
    ]
    for pat in patterns:
        label = re.sub(pat, "", label)
    return label.strip()


def _best_by_weight_then_lexical(edges: List["Edge"]) -> "Edge":
    """Select edge with highest weight, breaking ties lexicographically by target."""
    return min(edges, key=lambda e: (-e.weight, e.to_node))


def select_edge(
    node: "Node",
    outcome: Outcome,
    context: Context,
    graph: "Graph",
) -> Optional["Edge"]:
    """Select the next edge from the node's outgoing edges.

    Five-step priority:
    1. Condition-matching edges
    2. Preferred label match
    3. Suggested next IDs
    4 & 5. Highest weight + lexical tiebreak (unconditional only)
    """
    from .conditions import evaluate_condition

    edges = graph.outgoing_edges(node.id)
    if not edges:
        return None

    # Step 1: Condition matching
    condition_matched = []
    for edge in edges:
        if edge.condition:
            if evaluate_condition(edge.condition, outcome, context):
                condition_matched.append(edge)
    if condition_matched:
        return _best_by_weight_then_lexical(condition_matched)

    # Step 2: Preferred label match
    if outcome.preferred_label:
        norm_pref = _normalize_label(outcome.preferred_label)
        for edge in edges:
            if _normalize_label(edge.label) == norm_pref:
                return edge

    # Step 3: Suggested next IDs
    if outcome.suggested_next_ids:
        for suggested_id in outcome.suggested_next_ids:
            for edge in edges:
                if edge.to_node == suggested_id:
                    return edge

    # Step 4 & 5: Weight + lexical tiebreak (unconditional edges only)
    unconditional = [e for e in edges if not e.condition]
    if unconditional:
        return _best_by_weight_then_lexical(unconditional)

    # Final fallback: any edge
    return _best_by_weight_then_lexical(edges)


# ---------------------------------------------------------------------------
# Retry logic
# ---------------------------------------------------------------------------

def _build_retry_policy(node: "Node", graph: "Graph") -> RetryPolicy:
    """Build a retry policy for a node."""
    # Node-level max_retries takes precedence
    max_retries = node.max_retries
    if max_retries == 0:
        # Check graph default
        max_retries = 0  # default is no retries unless graph overrides
    max_attempts = max_retries + 1
    return RetryPolicy(max_attempts=max_attempts)


def _execute_with_retry(
    node: "Node",
    context: Context,
    graph: "Graph",
    logs_root: Path,
    retry_policy: RetryPolicy,
    handler: Any,
    emitter: EventEmitter,
    node_index: int,
    node_retries: Dict[str, int],
) -> Outcome:
    """Execute a node handler with retry policy."""
    import time as _time

    for attempt in range(1, retry_policy.max_attempts + 1):
        try:
            outcome = handler.execute(node, context, graph, logs_root)
        except Exception as exc:
            if attempt < retry_policy.max_attempts:
                delay = retry_policy.backoff.delay_for_attempt(attempt)
                emit_stage_retrying(emitter, node.id, node_index, attempt, delay)
                _time.sleep(delay)
                continue
            return Outcome(status=StageStatus.FAIL, failure_reason=str(exc))

        if outcome.status in (StageStatus.SUCCESS, StageStatus.PARTIAL_SUCCESS):
            node_retries.pop(node.id, None)
            return outcome

        if outcome.status == StageStatus.RETRY:
            if attempt < retry_policy.max_attempts:
                node_retries[node.id] = node_retries.get(node.id, 0) + 1
                delay = retry_policy.backoff.delay_for_attempt(attempt)
                emit_stage_retrying(emitter, node.id, node_index, attempt, delay)
                _time.sleep(delay)
                continue
            else:
                if node.allow_partial:
                    return Outcome(
                        status=StageStatus.PARTIAL_SUCCESS,
                        notes="Retries exhausted, partial accepted",
                    )
                return Outcome(status=StageStatus.FAIL, failure_reason="Max retries exceeded")

        if outcome.status == StageStatus.FAIL:
            return outcome

    return Outcome(status=StageStatus.FAIL, failure_reason="Max retries exceeded")


# ---------------------------------------------------------------------------
# Goal gate enforcement
# ---------------------------------------------------------------------------

def check_goal_gates(
    graph: "Graph",
    node_outcomes: Dict[str, Outcome],
) -> tuple[bool, Optional["Node"]]:
    """Check if all goal gate nodes have succeeded."""
    for node_id, outcome in node_outcomes.items():
        node = graph.nodes.get(node_id)
        if node and node.goal_gate:
            if outcome.status not in (StageStatus.SUCCESS, StageStatus.PARTIAL_SUCCESS):
                return False, node
    return True, None


def _get_retry_target(failed_gate: "Node", graph: "Graph") -> Optional[str]:
    """Find a retry target for a failed goal gate."""
    if failed_gate.retry_target and failed_gate.retry_target in graph.nodes:
        return failed_gate.retry_target
    if failed_gate.fallback_retry_target and failed_gate.fallback_retry_target in graph.nodes:
        return failed_gate.fallback_retry_target
    if graph.retry_target and graph.retry_target in graph.nodes:
        return graph.retry_target
    if graph.fallback_retry_target and graph.fallback_retry_target in graph.nodes:
        return graph.fallback_retry_target
    return None


# ---------------------------------------------------------------------------
# Run configuration
# ---------------------------------------------------------------------------

@dataclass
class RunConfig:
    logs_root: Optional[Path] = None
    run_id: Optional[str] = None
    resume_from: Optional[Path] = None  # Path to checkpoint.json


# ---------------------------------------------------------------------------
# Main execution function
# ---------------------------------------------------------------------------

def run_pipeline(
    graph: "Graph",
    context: Optional[Context] = None,
    registry: Optional["HandlerRegistry"] = None,
    config: Optional[RunConfig] = None,
    on_event: Optional[Callable] = None,
) -> Outcome:
    """Execute a pipeline graph from start to finish.

    Args:
        graph: Parsed and validated Graph.
        context: Shared context (created fresh if None).
        registry: Handler registry. Built with defaults if None.
        config: Run configuration (logs_root, run_id, etc.).
        on_event: Optional event handler callback.

    Returns:
        Final Outcome.
    """
    from .handlers.registry import build_default_registry

    if context is None:
        context = Context()
    if registry is None:
        registry = build_default_registry()
    if config is None:
        config = RunConfig()

    run_id = config.run_id or str(uuid.uuid4())[:8]
    logs_root = config.logs_root or Path(f"attractor_runs/{run_id}")
    logs_root.mkdir(parents=True, exist_ok=True)

    emitter = EventEmitter()
    if on_event:
        emitter.on(on_event)

    # Mirror graph attributes into context
    if graph.goal:
        context.set("graph.goal", graph.goal)
    context.set("run_id", run_id)

    # Write manifest
    manifest = {
        "name": graph.label,
        "goal": graph.goal,
        "run_id": run_id,
        "start_time": time.time(),
        "graph_id": graph.id,
    }
    (logs_root / "manifest.json").write_text(json.dumps(manifest, indent=2))

    # Resume from checkpoint if configured
    checkpoint = Checkpoint()
    completed_nodes: List[str] = []
    node_outcomes: Dict[str, Outcome] = {}
    node_retries: Dict[str, int] = {}

    if config.resume_from and config.resume_from.exists():
        checkpoint = Checkpoint.load(config.resume_from)
        completed_nodes = list(checkpoint.completed_nodes)
        node_retries = dict(checkpoint.node_retries)
        context.apply_updates(checkpoint.context_values)

    start_time = time.time()
    emit_pipeline_started(emitter, graph.label, run_id)

    try:
        last_outcome = _execute_loop(
            graph=graph,
            context=context,
            registry=registry,
            logs_root=logs_root,
            emitter=emitter,
            checkpoint=checkpoint,
            completed_nodes=completed_nodes,
            node_outcomes=node_outcomes,
            node_retries=node_retries,
            run_id=run_id,
        )
    except Exception as exc:
        duration = time.time() - start_time
        emit_pipeline_failed(emitter, str(exc), duration)
        return Outcome(status=StageStatus.FAIL, failure_reason=str(exc))

    duration = time.time() - start_time
    emit_pipeline_completed(emitter, duration)
    return last_outcome


def _execute_loop(
    graph: "Graph",
    context: Context,
    registry: "HandlerRegistry",
    logs_root: Path,
    emitter: EventEmitter,
    checkpoint: Checkpoint,
    completed_nodes: List[str],
    node_outcomes: Dict[str, Outcome],
    node_retries: Dict[str, int],
    run_id: str,
) -> Outcome:
    """Core execution loop."""
    # Find start node
    start_node = graph.find_start_node()
    if not start_node:
        raise RuntimeError("No start node found in graph")

    # If resuming, determine the next node after the checkpoint
    if checkpoint.current_node:
        current_node = _find_resume_node(graph, checkpoint, start_node)
    else:
        current_node = start_node

    last_outcome = Outcome(status=StageStatus.SUCCESS)
    node_index = len(completed_nodes)

    while True:
        node = graph.nodes.get(current_node.id)
        if not node:
            raise RuntimeError(f"Node '{current_node.id}' not found in graph")

        # Check for terminal node (exit point)
        if graph.is_exit_node(node):
            gate_ok, failed_gate = check_goal_gates(graph, node_outcomes)
            if not gate_ok and failed_gate:
                retry_target = _get_retry_target(failed_gate, graph)
                if retry_target:
                    current_node = graph.nodes[retry_target]
                    continue
                else:
                    raise RuntimeError(
                        f"Goal gate '{failed_gate.id}' unsatisfied and no retry target configured"
                    )
            break

        # Set current node in context
        context.set("current_node", node.id)

        # Skip already-completed nodes when resuming
        if node.id in completed_nodes:
            # Find next edge from this node using saved outcome
            saved_outcome = node_outcomes.get(node.id, last_outcome)
            next_edge = select_edge(node, saved_outcome, context, graph)
            if next_edge:
                current_node = graph.nodes[next_edge.to_node]
                continue
            break

        # Execute node handler with retry policy
        emit_stage_started(emitter, node.id, node_index)
        stage_start = time.time()

        handler = registry.resolve(node)
        retry_policy = _build_retry_policy(node, graph)

        outcome = _execute_with_retry(
            node=node,
            context=context,
            graph=graph,
            logs_root=logs_root,
            retry_policy=retry_policy,
            handler=handler,
            emitter=emitter,
            node_index=node_index,
            node_retries=node_retries,
        )

        stage_duration = time.time() - stage_start

        if outcome.status in (StageStatus.SUCCESS, StageStatus.PARTIAL_SUCCESS):
            emit_stage_completed(emitter, node.id, node_index, stage_duration)
        else:
            emit_stage_failed(emitter, node.id, node_index, outcome.failure_reason, False)

        if outcome.response_text and outcome.response_text.strip():
            emit_stage_response(emitter, node.label, outcome.response_text)

        # Record completion
        completed_nodes.append(node.id)
        node_outcomes[node.id] = outcome
        node_index += 1
        last_outcome = outcome

        # Apply context updates
        for k, v in outcome.context_updates.items():
            context.set(k, v)
        context.set("outcome", outcome.status.value)
        if outcome.preferred_label:
            context.set("preferred_label", outcome.preferred_label)

        # Save checkpoint
        checkpoint = Checkpoint(
            current_node=node.id,
            completed_nodes=list(completed_nodes),
            node_retries=dict(node_retries),
            context_values=context.snapshot(),
            logs=context.logs,
        )
        checkpoint.save(logs_root / "checkpoint.json")
        emit_checkpoint_saved(emitter, node.id)

        # Handle failure routing
        if outcome.status == StageStatus.FAIL:
            # Try fail edge first
            next_edge = select_edge(node, outcome, context, graph)
            if next_edge:
                if next_edge.loop_restart:
                    raise RuntimeError("loop_restart is not supported in this context")
                _evict_from(next_edge.to_node, completed_nodes, node_outcomes)
                current_node = graph.nodes[next_edge.to_node]
                continue

            # Try retry_target
            if node.retry_target and node.retry_target in graph.nodes:
                _evict_from(node.retry_target, completed_nodes, node_outcomes)
                current_node = graph.nodes[node.retry_target]
                continue

            if node.fallback_retry_target and node.fallback_retry_target in graph.nodes:
                _evict_from(node.fallback_retry_target, completed_nodes, node_outcomes)
                current_node = graph.nodes[node.fallback_retry_target]
                continue

            raise RuntimeError(
                f"Stage '{node.id}' failed with no outgoing fail edge or retry target: "
                f"{outcome.failure_reason}"
            )

        # Select next edge
        next_edge = select_edge(node, outcome, context, graph)
        if next_edge is None:
            break

        # Handle loop_restart
        if next_edge.loop_restart:
            # Restart the pipeline from the target node
            return _execute_loop(
                graph=graph,
                context=Context(),  # fresh context
                registry=registry,
                logs_root=logs_root.parent / f"{run_id}_restart",
                emitter=emitter,
                checkpoint=Checkpoint(),
                completed_nodes=[],
                node_outcomes={},
                node_retries={},
                run_id=run_id + "_restart",
            )

        _evict_from(next_edge.to_node, completed_nodes, node_outcomes)
        current_node = graph.nodes[next_edge.to_node]

    return last_outcome


def _evict_from(node_id: str, completed_nodes: List[str], node_outcomes: Dict[str, Any]) -> None:
    """Remove a node and all nodes recorded after it from the completed set.

    Called whenever the engine follows a back-edge (loop). The target node and
    every node that was appended to completed_nodes after it must re-execute,
    so they are evicted from both completed_nodes and node_outcomes.
    """
    if node_id not in completed_nodes:
        return
    idx = completed_nodes.index(node_id)
    evicted = completed_nodes[idx:]
    del completed_nodes[idx:]
    for evicted_id in evicted:
        node_outcomes.pop(evicted_id, None)


def _find_resume_node(
    graph: "Graph",
    checkpoint: Checkpoint,
    start_node: "Node",
) -> "Node":
    """Determine the node to resume execution from."""
    if checkpoint.current_node in graph.nodes:
        return graph.nodes[checkpoint.current_node]
    return start_node
