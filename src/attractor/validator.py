"""Validation and linting for Attractor pipeline graphs."""

from __future__ import annotations

from collections import deque
from typing import List, TYPE_CHECKING

from .models import Diagnostic, Severity

if TYPE_CHECKING:
    from .models import Graph


# ---------------------------------------------------------------------------
# Built-in lint rules
# ---------------------------------------------------------------------------

VALID_FIDELITY_MODES = {
    "full", "truncate", "compact",
    "summary:low", "summary:medium", "summary:high",
}

SHAPE_TO_TYPE = {
    "Mdiamond": "start",
    "Msquare": "exit",
    "box": "codergen",
    "hexagon": "wait.human",
    "diamond": "conditional",
    "component": "parallel",
    "tripleoctagon": "parallel.fan_in",
    "parallelogram": "tool",
    "house": "stack.manager_loop",
}

KNOWN_HANDLER_TYPES = set(SHAPE_TO_TYPE.values())


def _rule_start_node(graph: "Graph") -> List[Diagnostic]:
    """Exactly one start node required."""
    starts = [n for n in graph.nodes.values() if graph.is_start_node(n)]
    if len(starts) == 0:
        return [Diagnostic(
            rule="start_node",
            severity=Severity.ERROR,
            message="Pipeline must have exactly one start node (shape=Mdiamond or id='start')",
            fix="Add a node with shape=Mdiamond",
        )]
    if len(starts) > 1:
        return [Diagnostic(
            rule="start_node",
            severity=Severity.ERROR,
            message=f"Pipeline has {len(starts)} start nodes; exactly one is required",
            node_id=starts[1].id,
        )]
    return []


def _rule_terminal_node(graph: "Graph") -> List[Diagnostic]:
    """At least one exit node required."""
    exits = graph.find_exit_nodes()
    if not exits:
        return [Diagnostic(
            rule="terminal_node",
            severity=Severity.ERROR,
            message="Pipeline must have at least one exit node (shape=Msquare or id='exit'/'end')",
            fix="Add a node with shape=Msquare",
        )]
    return []


def _rule_reachability(graph: "Graph") -> List[Diagnostic]:
    """All nodes must be reachable from the start node."""
    start = graph.find_start_node()
    if not start:
        return []

    visited = set()
    queue = deque([start.id])
    while queue:
        nid = queue.popleft()
        if nid in visited:
            continue
        visited.add(nid)
        for edge in graph.outgoing_edges(nid):
            if edge.to_node not in visited:
                queue.append(edge.to_node)

    diags = []
    for nid in graph.nodes:
        if nid not in visited:
            diags.append(Diagnostic(
                rule="reachability",
                severity=Severity.ERROR,
                message=f"Node '{nid}' is not reachable from the start node",
                node_id=nid,
                fix=f"Add an edge leading to '{nid}' or remove it",
            ))
    return diags


def _rule_edge_target_exists(graph: "Graph") -> List[Diagnostic]:
    """Every edge target must reference an existing node."""
    diags = []
    for edge in graph.edges:
        if edge.to_node not in graph.nodes:
            diags.append(Diagnostic(
                rule="edge_target_exists",
                severity=Severity.ERROR,
                message=f"Edge target '{edge.to_node}' does not exist",
                edge=(edge.from_node, edge.to_node),
                fix=f"Define node '{edge.to_node}' or fix the edge target",
            ))
        if edge.from_node not in graph.nodes:
            diags.append(Diagnostic(
                rule="edge_target_exists",
                severity=Severity.ERROR,
                message=f"Edge source '{edge.from_node}' does not exist",
                edge=(edge.from_node, edge.to_node),
            ))
    return diags


def _rule_start_no_incoming(graph: "Graph") -> List[Diagnostic]:
    """Start node must have no incoming edges."""
    start = graph.find_start_node()
    if not start:
        return []
    incoming = graph.incoming_edges(start.id)
    if incoming:
        return [Diagnostic(
            rule="start_no_incoming",
            severity=Severity.ERROR,
            message=f"Start node '{start.id}' must have no incoming edges",
            node_id=start.id,
            fix="Remove edges pointing to the start node",
        )]
    return []


def _rule_exit_no_outgoing(graph: "Graph") -> List[Diagnostic]:
    """Exit nodes must have no outgoing edges."""
    diags = []
    for node in graph.find_exit_nodes():
        outgoing = graph.outgoing_edges(node.id)
        if outgoing:
            diags.append(Diagnostic(
                rule="exit_no_outgoing",
                severity=Severity.ERROR,
                message=f"Exit node '{node.id}' must have no outgoing edges",
                node_id=node.id,
                fix="Remove edges from the exit node",
            ))
    return diags


def _rule_condition_syntax(graph: "Graph") -> List[Diagnostic]:
    """Edge condition expressions must be syntactically valid."""
    from .conditions import evaluate_condition
    from .models import Outcome, Context, StageStatus

    diags = []
    dummy_outcome = Outcome(status=StageStatus.SUCCESS)
    dummy_context = Context()

    for edge in graph.edges:
        if not edge.condition:
            continue
        try:
            evaluate_condition(edge.condition, dummy_outcome, dummy_context)
        except Exception as e:
            diags.append(Diagnostic(
                rule="condition_syntax",
                severity=Severity.ERROR,
                message=f"Invalid condition expression '{edge.condition}': {e}",
                edge=(edge.from_node, edge.to_node),
            ))
    return diags


def _rule_stylesheet_syntax(graph: "Graph") -> List[Diagnostic]:
    """model_stylesheet must parse without error."""
    css = graph.model_stylesheet
    if not css:
        return []
    from .stylesheet import _parse_stylesheet, StylesheetParseError
    try:
        _parse_stylesheet(css)
    except StylesheetParseError as e:
        return [Diagnostic(
            rule="stylesheet_syntax",
            severity=Severity.ERROR,
            message=f"Invalid model_stylesheet: {e}",
        )]
    return []


def _rule_type_known(graph: "Graph") -> List[Diagnostic]:
    """Node type values should be recognized."""
    diags = []
    for node in graph.nodes.values():
        t = node.type
        if t and t not in KNOWN_HANDLER_TYPES:
            diags.append(Diagnostic(
                rule="type_known",
                severity=Severity.WARNING,
                message=f"Unknown handler type '{t}' on node '{node.id}'",
                node_id=node.id,
            ))
    return diags


def _rule_fidelity_valid(graph: "Graph") -> List[Diagnostic]:
    """Fidelity mode values must be valid."""
    diags = []
    for node in graph.nodes.values():
        f = node.fidelity
        if f and f not in VALID_FIDELITY_MODES:
            diags.append(Diagnostic(
                rule="fidelity_valid",
                severity=Severity.WARNING,
                message=f"Unknown fidelity mode '{f}' on node '{node.id}'",
                node_id=node.id,
            ))
    for edge in graph.edges:
        f = edge.fidelity
        if f and f not in VALID_FIDELITY_MODES:
            diags.append(Diagnostic(
                rule="fidelity_valid",
                severity=Severity.WARNING,
                message=f"Unknown fidelity mode '{f}' on edge {edge.from_node} -> {edge.to_node}",
                edge=(edge.from_node, edge.to_node),
            ))
    return diags


def _rule_retry_target_exists(graph: "Graph") -> List[Diagnostic]:
    """retry_target and fallback_retry_target must reference existing nodes."""
    diags = []
    for node in graph.nodes.values():
        for attr in ("retry_target", "fallback_retry_target"):
            target = node.attrs.get(attr, "")
            if target and target not in graph.nodes:
                diags.append(Diagnostic(
                    rule="retry_target_exists",
                    severity=Severity.WARNING,
                    message=f"Node '{node.id}' has {attr}='{target}' but that node does not exist",
                    node_id=node.id,
                ))
    # Check graph-level too
    for attr in ("retry_target", "fallback_retry_target"):
        target = graph.attrs.get(attr, "")
        if target and target not in graph.nodes:
            diags.append(Diagnostic(
                rule="retry_target_exists",
                severity=Severity.WARNING,
                message=f"Graph has {attr}='{target}' but that node does not exist",
            ))
    return diags


def _rule_goal_gate_has_retry(graph: "Graph") -> List[Diagnostic]:
    """goal_gate=true nodes should have a retry_target."""
    diags = []
    for node in graph.nodes.values():
        if node.goal_gate:
            if not node.retry_target and not node.fallback_retry_target:
                if not graph.retry_target and not graph.fallback_retry_target:
                    diags.append(Diagnostic(
                        rule="goal_gate_has_retry",
                        severity=Severity.WARNING,
                        message=(
                            f"Node '{node.id}' has goal_gate=true but no retry_target. "
                            "Pipeline may fail to recover if this gate is not satisfied."
                        ),
                        node_id=node.id,
                        fix="Set retry_target on the node or graph",
                    ))
    return diags


def _rule_prompt_on_llm_nodes(graph: "Graph") -> List[Diagnostic]:
    """Codergen nodes should have a prompt or label."""
    diags = []
    for node in graph.nodes.values():
        # Determine handler type
        handler_type = node.type or SHAPE_TO_TYPE.get(node.shape, "codergen")
        if handler_type == "codergen":
            if not node.prompt and node.label == node.id:
                diags.append(Diagnostic(
                    rule="prompt_on_llm_nodes",
                    severity=Severity.WARNING,
                    message=(
                        f"LLM node '{node.id}' has no prompt or label. "
                        "The node ID will be used as the prompt."
                    ),
                    node_id=node.id,
                    fix="Add a 'prompt' or 'label' attribute",
                ))
    return diags


BUILT_IN_RULES = [
    _rule_start_node,
    _rule_terminal_node,
    _rule_reachability,
    _rule_edge_target_exists,
    _rule_start_no_incoming,
    _rule_exit_no_outgoing,
    _rule_condition_syntax,
    _rule_stylesheet_syntax,
    _rule_type_known,
    _rule_fidelity_valid,
    _rule_retry_target_exists,
    _rule_goal_gate_has_retry,
    _rule_prompt_on_llm_nodes,
]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class ValidationError(Exception):
    def __init__(self, diagnostics: List[Diagnostic]) -> None:
        self.diagnostics = diagnostics
        messages = "\n".join(str(d) for d in diagnostics)
        super().__init__(f"Pipeline validation failed:\n{messages}")


def validate(graph: "Graph", extra_rules: list | None = None) -> List[Diagnostic]:
    """Run all lint rules against the graph and return diagnostics."""
    rules = list(BUILT_IN_RULES)
    if extra_rules:
        rules.extend(extra_rules)
    diags: List[Diagnostic] = []
    for rule in rules:
        diags.extend(rule(graph))
    return diags


def validate_or_raise(graph: "Graph", extra_rules: list | None = None) -> List[Diagnostic]:
    """Validate and raise ValidationError if any ERROR-severity diagnostics found."""
    diags = validate(graph, extra_rules)
    errors = [d for d in diags if d.severity == Severity.ERROR]
    if errors:
        raise ValidationError(errors)
    return diags
