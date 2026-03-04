"""Wait-for-human handler - blocks until a human selects an option."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple, TYPE_CHECKING

from .base import Handler
from ..models import Answer, AnswerValue, Option, Outcome, Question, QuestionType, StageStatus

if TYPE_CHECKING:
    from ..interviewer import Interviewer
    from ..models import Context, Graph, Node


# Accelerator key extraction patterns
_ACCEL_PATTERNS = [
    re.compile(r"^\[([A-Za-z0-9])\]\s+"),   # [K] Label
    re.compile(r"^([A-Za-z0-9])\)\s+"),       # K) Label
    re.compile(r"^([A-Za-z0-9])\s+-\s+"),     # K - Label
]


def parse_accelerator_key(label: str) -> str:
    """Extract accelerator key from an edge label."""
    for pattern in _ACCEL_PATTERNS:
        m = pattern.match(label)
        if m:
            return m.group(1).upper()
    # Fall back to first character
    if label:
        return label[0].upper()
    return "?"


def _normalize_label(label: str) -> str:
    """Normalize a label for comparison (lowercase, strip accelerator prefix)."""
    label = label.strip().lower()
    for pattern in _ACCEL_PATTERNS:
        m = pattern.match(label)
        if m:
            # Strip the accelerator prefix
            label = label[m.end():]
            break
    return label.strip()


class WaitForHumanHandler(Handler):
    """Blocks pipeline execution until a human selects an option.

    Options are derived from the node's outgoing edges.
    """

    def __init__(self, interviewer: Optional["Interviewer"] = None) -> None:
        from ..interviewer import AutoApproveInterviewer
        self.interviewer = interviewer or AutoApproveInterviewer()

    def execute(self, node: "Node", context: "Context", graph: "Graph", logs_root: Path) -> Outcome:
        # Freeform text input mode: collect free text from the user and store it
        # in the context under the key specified by human.freeform.context_key
        # (defaults to "human.freeform.text"). The single outgoing edge is taken
        # unconditionally.
        if node.attrs.get("human.freeform", "").lower() == "true":
            prompt_text = node.label or "Enter your input:"
            question = Question(
                text=prompt_text,
                type=QuestionType.FREEFORM,
                stage=node.id,
            )
            answer = self.interviewer.ask(question)
            context_key = node.attrs.get("human.freeform.context_key", "human.freeform.text")
            edges = graph.outgoing_edges(node.id)
            next_ids = [edges[0].to_node] if edges else []
            return Outcome(
                status=StageStatus.SUCCESS,
                suggested_next_ids=next_ids,
                context_updates={context_key: answer.text or str(answer.value or "")},
            )

        # 1. Derive choices from outgoing edges
        edges = graph.outgoing_edges(node.id)
        if not edges:
            return Outcome(
                status=StageStatus.FAIL,
                failure_reason="No outgoing edges for human gate",
            )

        choices: List[Tuple[str, str, str]] = []  # (key, label, to_node)
        for edge in edges:
            label = edge.label or edge.to_node
            key = parse_accelerator_key(label)
            choices.append((key, label, edge.to_node))

        # 2. Build question
        options = [Option(key=c[0], label=c[1]) for c in choices]
        question = Question(
            text=node.label or "Select an option:",
            type=QuestionType.MULTIPLE_CHOICE,
            options=options,
            stage=node.id,
        )

        # Apply timeout if configured
        timeout_str = node.attrs.get("human.timeout_seconds")
        if timeout_str:
            try:
                question.timeout_seconds = float(timeout_str)
            except ValueError:
                pass

        # 3. Present to interviewer
        answer = self.interviewer.ask(question)

        # 4. Handle timeout/skip
        if answer.value == AnswerValue.TIMEOUT:
            default_choice = node.attrs.get("human.default_choice", "")
            if default_choice:
                # Find the matching choice
                for key, label, to_node in choices:
                    if key.upper() == default_choice.upper() or to_node == default_choice:
                        return Outcome(
                            status=StageStatus.SUCCESS,
                            suggested_next_ids=[to_node],
                            context_updates={
                                "human.gate.selected": key,
                                "human.gate.label": label,
                            },
                        )
            return Outcome(
                status=StageStatus.RETRY,
                failure_reason="Human gate timeout, no default choice configured",
            )

        if answer.value == AnswerValue.SKIPPED:
            return Outcome(
                status=StageStatus.FAIL,
                failure_reason="Human skipped interaction",
            )

        # 5. Find matching choice
        selected_key = None
        selected_label = None
        selected_to = None

        if answer.selected_option:
            # Direct option match
            for key, label, to_node in choices:
                if key.upper() == answer.selected_option.key.upper():
                    selected_key, selected_label, selected_to = key, label, to_node
                    break

        if selected_to is None and answer.value:
            # Try to match by key or label
            resp = str(answer.value).strip().upper()
            for key, label, to_node in choices:
                if key.upper() == resp or _normalize_label(label) == resp.lower():
                    selected_key, selected_label, selected_to = key, label, to_node
                    break

        if selected_to is None and choices:
            # Fallback to first choice
            selected_key, selected_label, selected_to = choices[0]

        return Outcome(
            status=StageStatus.SUCCESS,
            suggested_next_ids=[selected_to] if selected_to else [],
            context_updates={
                "human.gate.selected": selected_key or "",
                "human.gate.label": selected_label or "",
            },
        )
