"""Parallel fan-out and fan-in handlers."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from .base import Handler
from ..models import Outcome, StageStatus

if TYPE_CHECKING:
    from ..models import Context, Graph, Node


class ParallelHandler(Handler):
    """Fans out execution to multiple branches concurrently."""

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        branches = graph.outgoing_edges(node.id)
        if not branches:
            return Outcome(status=StageStatus.FAIL, failure_reason="Parallel node has no outgoing edges")

        join_policy = node.attrs.get("join_policy", "wait_all")
        error_policy = node.attrs.get("error_policy", "continue")
        max_parallel = int(node.attrs.get("max_parallel", 4))

        results: List[Dict[str, Any]] = []
        results_lock = threading.Lock()

        def run_branch(edge, idx: int) -> None:
            branch_context = context.clone()
            branch_outcome = _execute_branch(
                start_node_id=edge.to_node,
                context=branch_context,
                graph=graph,
                logs_root=logs_root / node.id / f"branch_{idx}",
            )
            with results_lock:
                results.append({
                    "branch": edge.to_node,
                    "index": idx,
                    "outcome": branch_outcome.status.value,
                    "notes": branch_outcome.notes,
                    "failure_reason": branch_outcome.failure_reason,
                })

        # Execute branches with bounded parallelism
        semaphore = threading.Semaphore(max_parallel)
        threads = []

        for idx, edge in enumerate(branches):
            def _run(e=edge, i=idx):
                with semaphore:
                    run_branch(e, i)

            t = threading.Thread(target=_run, daemon=True)
            threads.append(t)

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        success_count = sum(1 for r in results if r["outcome"] == "success")
        fail_count = sum(1 for r in results if r["outcome"] == "fail")

        if join_policy == "wait_all":
            if fail_count == 0:
                final_status = StageStatus.SUCCESS
            else:
                final_status = StageStatus.PARTIAL_SUCCESS
        elif join_policy == "first_success":
            final_status = StageStatus.SUCCESS if success_count > 0 else StageStatus.FAIL
        else:
            final_status = StageStatus.SUCCESS if fail_count == 0 else StageStatus.PARTIAL_SUCCESS

        context.set("parallel.results", json.dumps(results))

        return Outcome(
            status=final_status,
            context_updates={"parallel.results": json.dumps(results)},
            notes=f"Parallel: {success_count} succeeded, {fail_count} failed",
        )


def _execute_branch(
    start_node_id: str,
    context: "Context",
    graph: "Graph",
    logs_root: Path,
) -> Outcome:
    """Execute a single parallel branch starting from start_node_id."""
    from .registry import build_default_registry

    registry = build_default_registry()
    current_id = start_node_id
    last_outcome = Outcome(status=StageStatus.SUCCESS)

    visited = set()
    while current_id and current_id not in visited:
        visited.add(current_id)
        node = graph.nodes.get(current_id)
        if not node:
            break

        # Stop at exit nodes or fan-in nodes (they'll be handled by the main engine)
        if graph.is_exit_node(node):
            break
        handler_type = node.type or _shape_to_type(node.shape)
        if handler_type == "parallel.fan_in":
            break

        handler = registry.resolve(node)
        try:
            last_outcome = handler.execute(node, context, graph, logs_root)
        except Exception as exc:
            last_outcome = Outcome(status=StageStatus.FAIL, failure_reason=str(exc))
            break

        if last_outcome.status == StageStatus.FAIL:
            break

        # Select next edge (simple: first unconditional or success edge)
        from ..conditions import evaluate_condition
        edges = graph.outgoing_edges(current_id)
        next_id = None
        for edge in edges:
            if not edge.condition or evaluate_condition(edge.condition, last_outcome, context):
                next_id = edge.to_node
                break
        current_id = next_id  # type: ignore

    return last_outcome


def _shape_to_type(shape: str) -> str:
    from ..validator import SHAPE_TO_TYPE
    return SHAPE_TO_TYPE.get(shape, "codergen")


class FanInHandler(Handler):
    """Consolidates results from a preceding parallel node."""

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        raw = context.get("parallel.results", "")
        if not raw:
            return Outcome(status=StageStatus.FAIL, failure_reason="No parallel results to evaluate")

        try:
            results = json.loads(str(raw))
        except (json.JSONDecodeError, TypeError):
            return Outcome(status=StageStatus.FAIL, failure_reason="Could not parse parallel results")

        if not results:
            return Outcome(status=StageStatus.FAIL, failure_reason="Empty parallel results")

        # Heuristic selection
        OUTCOME_RANK = {"success": 0, "partial_success": 1, "retry": 2, "fail": 3}
        best = min(results, key=lambda r: (
            OUTCOME_RANK.get(r.get("outcome", "fail"), 3),
            r.get("index", 0),
        ))

        return Outcome(
            status=StageStatus.SUCCESS,
            context_updates={
                "parallel.fan_in.best_id": best.get("branch", ""),
                "parallel.fan_in.best_outcome": best.get("outcome", ""),
            },
            notes=f"Fan-in selected best candidate: {best.get('branch', '')}",
        )
