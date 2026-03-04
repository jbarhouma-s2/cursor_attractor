"""Attractor: DOT-based pipeline runner for multi-stage AI workflows."""

from .models import (
    Graph,
    Node,
    Edge,
    Outcome,
    StageStatus,
    Context,
    Checkpoint,
)
from .parser import parse_dot
from .validator import validate, validate_or_raise
from .engine import run_pipeline

__all__ = [
    "Graph",
    "Node",
    "Edge",
    "Outcome",
    "StageStatus",
    "Context",
    "Checkpoint",
    "parse_dot",
    "validate",
    "validate_or_raise",
    "run_pipeline",
]
