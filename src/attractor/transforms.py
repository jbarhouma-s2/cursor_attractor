"""AST transforms applied to the graph after parsing and before validation."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Graph


class Transform:
    """Base class for graph transforms."""

    def apply(self, graph: "Graph") -> "Graph":
        raise NotImplementedError


class VariableExpansionTransform(Transform):
    """Expand $goal in node prompt attributes."""

    def apply(self, graph: "Graph") -> "Graph":
        goal = graph.goal
        if not goal:
            return graph
        for node in graph.nodes.values():
            if "prompt" in node.attrs and "$goal" in str(node.attrs["prompt"]):
                node.attrs["prompt"] = str(node.attrs["prompt"]).replace("$goal", goal)
            if "label" in node.attrs and "$goal" in str(node.attrs["label"]):
                node.attrs["label"] = str(node.attrs["label"]).replace("$goal", goal)
        return graph


class StylesheetApplicationTransform(Transform):
    """Apply model_stylesheet to resolve LLM configuration per node."""

    def apply(self, graph: "Graph") -> "Graph":
        from .stylesheet import apply_stylesheet
        apply_stylesheet(graph)
        return graph


def prepare_pipeline(dot_source: str, extra_transforms: list | None = None) -> tuple:
    """Parse, transform, and validate a pipeline from DOT source.

    Returns (graph, diagnostics).
    """
    from .parser import parse_dot
    from .validator import validate

    graph = parse_dot(dot_source)

    transforms = [
        VariableExpansionTransform(),
        StylesheetApplicationTransform(),
    ]
    if extra_transforms:
        transforms.extend(extra_transforms)

    for transform in transforms:
        graph = transform.apply(graph)

    diagnostics = validate(graph)
    return graph, diagnostics
