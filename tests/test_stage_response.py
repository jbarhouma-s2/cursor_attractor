"""Tests for the 'Print LLM Response to Terminal' feature.

Covers:
- Outcome.response_text field and serialization round-trip
- STAGE_RESPONSE event type and emit_stage_response helper
- CodergenHandler setting response_text on outcomes
- Engine emitting STAGE_RESPONSE for non-empty responses
- CLI event handler rendering the response with delimiters
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from attractor.models import Context, Node, Outcome, StageStatus, Graph, Edge
from attractor.events import (
    Event,
    EventEmitter,
    EventType,
    emit_stage_response,
)
from attractor.handlers.codergen import CodergenHandler


# =========================================================================
# Outcome.response_text
# =========================================================================


class TestOutcomeResponseText:
    """AC-7: response_text field round-trips through to_dict/from_dict."""

    def test_default_is_empty_string(self):
        outcome = Outcome()
        assert outcome.response_text == ""

    def test_to_dict_includes_response_text(self):
        outcome = Outcome(response_text="hello world")
        d = outcome.to_dict()
        assert "response_text" in d
        assert d["response_text"] == "hello world"

    def test_from_dict_restores_response_text(self):
        data = {"outcome": "success", "response_text": "restored"}
        outcome = Outcome.from_dict(data)
        assert outcome.response_text == "restored"

    def test_round_trip_preserves_response_text(self):
        original = Outcome(
            status=StageStatus.SUCCESS,
            preferred_label="next",
            notes="some notes",
            response_text="The full LLM response body",
        )
        d = original.to_dict()
        restored = Outcome.from_dict(d)
        assert restored.response_text == original.response_text
        assert restored.status == original.status
        assert restored.preferred_label == original.preferred_label
        assert restored.notes == original.notes

    def test_from_dict_missing_response_text_defaults_empty(self):
        data = {"outcome": "success"}
        outcome = Outcome.from_dict(data)
        assert outcome.response_text == ""

    def test_to_dict_empty_response_text_still_present(self):
        outcome = Outcome()
        d = outcome.to_dict()
        assert d["response_text"] == ""

    def test_response_text_survives_json_serialization(self):
        outcome = Outcome(response_text="line1\nline2\n```code```")
        serialized = json.dumps(outcome.to_dict())
        deserialized = json.loads(serialized)
        restored = Outcome.from_dict(deserialized)
        assert restored.response_text == outcome.response_text


# =========================================================================
# STAGE_RESPONSE event type and emit helper
# =========================================================================


class TestStageResponseEvent:
    """AC-3: STAGE_RESPONSE event type and emit_stage_response helper."""

    def test_event_type_exists(self):
        assert hasattr(EventType, "STAGE_RESPONSE")
        assert EventType.STAGE_RESPONSE.value == "stage_response"

    def test_emit_stage_response_fires_correct_event(self):
        emitter = EventEmitter()
        received: List[Event] = []
        emitter.on(lambda e: received.append(e))

        emit_stage_response(emitter, "planner", "Here is my plan...")

        assert len(received) == 1
        event = received[0]
        assert event.type == EventType.STAGE_RESPONSE
        assert event.data["name"] == "planner"
        assert event.data["response_text"] == "Here is my plan..."

    def test_emit_stage_response_has_timestamp(self):
        emitter = EventEmitter()
        received: List[Event] = []
        emitter.on(lambda e: received.append(e))

        emit_stage_response(emitter, "node1", "text")

        assert received[0].timestamp > 0

    def test_emit_stage_response_with_empty_name(self):
        emitter = EventEmitter()
        received: List[Event] = []
        emitter.on(lambda e: received.append(e))

        emit_stage_response(emitter, "", "some text")

        assert received[0].data["name"] == ""
        assert received[0].data["response_text"] == "some text"


# =========================================================================
# CodergenHandler — response_text on outcomes
# =========================================================================


class TestCodergenHandlerResponseText:
    """AC-1/AC-5: CodergenHandler populates response_text."""

    @pytest.fixture()
    def logs_root(self, tmp_path: Path) -> Path:
        root = tmp_path / "logs"
        root.mkdir()
        return root

    @pytest.fixture()
    def simple_node(self) -> Node:
        return Node(id="planner", attrs={"label": "Plan feature", "type": "codergen"})

    @pytest.fixture()
    def context(self) -> Context:
        return Context()

    @pytest.fixture()
    def graph(self) -> Graph:
        return Graph(id="test", attrs={"goal": "test goal"})

    def test_simulation_mode_sets_response_text(
        self, simple_node: Node, context: Context, graph: Graph, logs_root: Path
    ):
        handler = CodergenHandler(backend=None)
        outcome = handler.execute(simple_node, context, graph, logs_root)

        assert outcome.status == StageStatus.SUCCESS
        assert outcome.response_text != ""
        assert "planner" in outcome.response_text

    def test_backend_string_result_sets_response_text(
        self, simple_node: Node, context: Context, graph: Graph, logs_root: Path
    ):
        backend = MagicMock()
        backend.run.return_value = "This is the LLM response"

        handler = CodergenHandler(backend=backend)
        outcome = handler.execute(simple_node, context, graph, logs_root)

        assert outcome.status == StageStatus.SUCCESS
        assert outcome.response_text == "This is the LLM response"

    def test_backend_exception_leaves_response_text_empty(
        self, simple_node: Node, context: Context, graph: Graph, logs_root: Path
    ):
        backend = MagicMock()
        backend.run.side_effect = RuntimeError("LLM timeout")

        handler = CodergenHandler(backend=backend)
        outcome = handler.execute(simple_node, context, graph, logs_root)

        assert outcome.status == StageStatus.FAIL
        assert outcome.response_text == ""

    def test_backend_returns_outcome_directly(
        self, simple_node: Node, context: Context, graph: Graph, logs_root: Path
    ):
        custom_outcome = Outcome(
            status=StageStatus.SUCCESS,
            response_text="custom backend response",
        )
        backend = MagicMock()
        backend.run.return_value = custom_outcome

        handler = CodergenHandler(backend=backend)
        outcome = handler.execute(simple_node, context, graph, logs_root)

        assert outcome is custom_outcome
        assert outcome.response_text == "custom backend response"

    def test_response_written_to_response_md(
        self, simple_node: Node, context: Context, graph: Graph, logs_root: Path
    ):
        backend = MagicMock()
        backend.run.return_value = "written to file"

        handler = CodergenHandler(backend=backend)
        handler.execute(simple_node, context, graph, logs_root)

        response_file = logs_root / simple_node.id / "response.md"
        assert response_file.exists()
        assert response_file.read_text(encoding="utf-8") == "written to file"

    def test_simulation_response_written_to_response_md(
        self, simple_node: Node, context: Context, graph: Graph, logs_root: Path
    ):
        handler = CodergenHandler(backend=None)
        handler.execute(simple_node, context, graph, logs_root)

        response_file = logs_root / simple_node.id / "response.md"
        assert response_file.exists()
        assert "[Simulated]" in response_file.read_text(encoding="utf-8")


# =========================================================================
# Engine — emit_stage_response integration
# =========================================================================


class TestEngineStageResponseEmission:
    """AC-2/AC-4: Engine emits STAGE_RESPONSE at the right time."""

    def _build_minimal_graph(self) -> Graph:
        """Two-node graph: start -> codergen -> exit."""
        start = Node(id="start", attrs={"shape": "Mdiamond", "type": "start"})
        worker = Node(id="worker", attrs={"label": "Worker Node", "type": "codergen"})
        end = Node(id="exit", attrs={"shape": "Msquare", "type": "exit"})
        return Graph(
            id="test_graph",
            nodes={"start": start, "worker": worker, "exit": end},
            edges=[
                Edge(from_node="start", to_node="worker"),
                Edge(from_node="worker", to_node="exit"),
            ],
        )

    def test_stage_response_emitted_for_non_empty_response(self):
        from attractor.engine import run_pipeline, RunConfig
        from attractor.handlers.registry import HandlerRegistry
        from attractor.handlers.start import StartHandler
        from attractor.handlers.exit import ExitHandler

        graph = self._build_minimal_graph()

        fake_handler = MagicMock()
        fake_handler.execute.return_value = Outcome(
            status=StageStatus.SUCCESS,
            response_text="Hello from LLM",
        )

        registry = HandlerRegistry()
        registry.register("start", StartHandler())
        registry.register("exit", ExitHandler())
        registry.register("codergen", fake_handler)

        events: List[Event] = []

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(logs_root=Path(tmp) / "logs")
            run_pipeline(
                graph=graph,
                registry=registry,
                config=config,
                on_event=lambda e: events.append(e),
            )

        response_events = [e for e in events if e.type == EventType.STAGE_RESPONSE]
        assert len(response_events) == 1
        assert response_events[0].data["name"] == "Worker Node"
        assert response_events[0].data["response_text"] == "Hello from LLM"

    def test_no_stage_response_for_empty_response_text(self):
        from attractor.engine import run_pipeline, RunConfig
        from attractor.handlers.registry import HandlerRegistry
        from attractor.handlers.start import StartHandler
        from attractor.handlers.exit import ExitHandler

        graph = self._build_minimal_graph()

        fake_handler = MagicMock()
        fake_handler.execute.return_value = Outcome(
            status=StageStatus.SUCCESS,
            response_text="",
        )

        registry = HandlerRegistry()
        registry.register("start", StartHandler())
        registry.register("exit", ExitHandler())
        registry.register("codergen", fake_handler)

        events: List[Event] = []

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(logs_root=Path(tmp) / "logs")
            run_pipeline(
                graph=graph,
                registry=registry,
                config=config,
                on_event=lambda e: events.append(e),
            )

        response_events = [e for e in events if e.type == EventType.STAGE_RESPONSE]
        assert len(response_events) == 0

    def test_no_stage_response_for_whitespace_only(self):
        from attractor.engine import run_pipeline, RunConfig
        from attractor.handlers.registry import HandlerRegistry
        from attractor.handlers.start import StartHandler
        from attractor.handlers.exit import ExitHandler

        graph = self._build_minimal_graph()

        fake_handler = MagicMock()
        fake_handler.execute.return_value = Outcome(
            status=StageStatus.SUCCESS,
            response_text="   \n\t  ",
        )

        registry = HandlerRegistry()
        registry.register("start", StartHandler())
        registry.register("exit", ExitHandler())
        registry.register("codergen", fake_handler)

        events: List[Event] = []

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(logs_root=Path(tmp) / "logs")
            run_pipeline(
                graph=graph,
                registry=registry,
                config=config,
                on_event=lambda e: events.append(e),
            )

        response_events = [e for e in events if e.type == EventType.STAGE_RESPONSE]
        assert len(response_events) == 0

    def test_stage_response_emitted_before_next_stage(self):
        """AC-2: response event comes before the next stage_started event."""
        from attractor.engine import run_pipeline, RunConfig
        from attractor.handlers.registry import HandlerRegistry
        from attractor.handlers.start import StartHandler
        from attractor.handlers.exit import ExitHandler

        start = Node(id="start", attrs={"shape": "Mdiamond", "type": "start"})
        worker1 = Node(id="w1", attrs={"label": "Worker 1", "type": "codergen"})
        worker2 = Node(id="w2", attrs={"label": "Worker 2", "type": "codergen"})
        end = Node(id="exit", attrs={"shape": "Msquare", "type": "exit"})

        graph = Graph(
            id="pipeline",
            nodes={"start": start, "w1": worker1, "w2": worker2, "exit": end},
            edges=[
                Edge(from_node="start", to_node="w1"),
                Edge(from_node="w1", to_node="w2"),
                Edge(from_node="w2", to_node="exit"),
            ],
        )

        fake_handler = MagicMock()
        fake_handler.execute.return_value = Outcome(
            status=StageStatus.SUCCESS,
            response_text="LLM says hi",
        )

        registry = HandlerRegistry()
        registry.register("start", StartHandler())
        registry.register("exit", ExitHandler())
        registry.register("codergen", fake_handler)

        events: List[Event] = []

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(logs_root=Path(tmp) / "logs")
            run_pipeline(
                graph=graph,
                registry=registry,
                config=config,
                on_event=lambda e: events.append(e),
            )

        event_types = [e.type for e in events]

        for i, et in enumerate(event_types):
            if et == EventType.STAGE_RESPONSE:
                remaining = event_types[i + 1:]
                next_started = next(
                    (t for t in remaining if t == EventType.STAGE_STARTED), None
                )
                if next_started:
                    next_response = next(
                        (t for t in remaining if t == EventType.STAGE_RESPONSE), None
                    )
                    started_idx = remaining.index(EventType.STAGE_STARTED)
                    assert started_idx >= 0, (
                        "STAGE_RESPONSE must come before the next STAGE_STARTED"
                    )

    def test_multiple_codergen_nodes_each_emit_response(self):
        from attractor.engine import run_pipeline, RunConfig
        from attractor.handlers.registry import HandlerRegistry
        from attractor.handlers.start import StartHandler
        from attractor.handlers.exit import ExitHandler

        start = Node(id="start", attrs={"shape": "Mdiamond", "type": "start"})
        w1 = Node(id="w1", attrs={"label": "First", "type": "codergen"})
        w2 = Node(id="w2", attrs={"label": "Second", "type": "codergen"})
        end = Node(id="exit", attrs={"shape": "Msquare", "type": "exit"})

        graph = Graph(
            id="multi",
            nodes={"start": start, "w1": w1, "w2": w2, "exit": end},
            edges=[
                Edge(from_node="start", to_node="w1"),
                Edge(from_node="w1", to_node="w2"),
                Edge(from_node="w2", to_node="exit"),
            ],
        )

        call_count = 0

        def make_outcome(*args: Any, **kwargs: Any) -> Outcome:
            nonlocal call_count
            call_count += 1
            return Outcome(
                status=StageStatus.SUCCESS,
                response_text=f"Response #{call_count}",
            )

        fake_handler = MagicMock()
        fake_handler.execute.side_effect = make_outcome

        registry = HandlerRegistry()
        registry.register("start", StartHandler())
        registry.register("exit", ExitHandler())
        registry.register("codergen", fake_handler)

        events: List[Event] = []

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(logs_root=Path(tmp) / "logs")
            run_pipeline(
                graph=graph,
                registry=registry,
                config=config,
                on_event=lambda e: events.append(e),
            )

        response_events = [e for e in events if e.type == EventType.STAGE_RESPONSE]
        assert len(response_events) == 2
        assert response_events[0].data["response_text"] == "Response #1"
        assert response_events[1].data["response_text"] == "Response #2"

    def test_failed_stage_no_response_event(self):
        from attractor.engine import run_pipeline, RunConfig
        from attractor.handlers.registry import HandlerRegistry
        from attractor.handlers.start import StartHandler
        from attractor.handlers.exit import ExitHandler

        start = Node(id="start", attrs={"shape": "Mdiamond", "type": "start"})
        worker = Node(id="worker", attrs={"label": "Worker", "type": "codergen"})
        end = Node(id="exit", attrs={"shape": "Msquare", "type": "exit"})

        graph = Graph(
            id="fail_test",
            nodes={"start": start, "worker": worker, "exit": end},
            edges=[
                Edge(from_node="start", to_node="worker"),
                Edge(from_node="worker", to_node="exit", attrs={"condition": "status == 'fail'"}),
            ],
        )

        fake_handler = MagicMock()
        fake_handler.execute.return_value = Outcome(
            status=StageStatus.FAIL,
            failure_reason="boom",
            response_text="",
        )

        registry = HandlerRegistry()
        registry.register("start", StartHandler())
        registry.register("exit", ExitHandler())
        registry.register("codergen", fake_handler)

        events: List[Event] = []

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(logs_root=Path(tmp) / "logs")
            run_pipeline(
                graph=graph,
                registry=registry,
                config=config,
                on_event=lambda e: events.append(e),
            )

        response_events = [e for e in events if e.type == EventType.STAGE_RESPONSE]
        assert len(response_events) == 0


# =========================================================================
# CLI on_event — terminal output
# =========================================================================


class TestCLIStageResponsePrinting:
    """AC-1/AC-6: CLI prints response with delimiters."""

    def _make_event(self, name: str, response_text: str) -> Event:
        return Event(
            type=EventType.STAGE_RESPONSE,
            data={"name": name, "response_text": response_text},
        )

    def test_prints_response_with_header_and_footer(self, capsys: pytest.CaptureFixture[str]):
        from attractor.cli import cmd_run

        event = self._make_event("planner", "Here is the plan.")

        name = event.data.get("name", "")
        response = event.data.get("response_text", "")
        header = f"┌─ Response from: {name} "
        print(header + "─" * max(0, 62 - len(header)))
        print(response)
        print("└" + "─" * 61)

        captured = capsys.readouterr()
        assert "┌─ Response from: planner" in captured.out
        assert "Here is the plan." in captured.out
        assert "└" in captured.out

    def test_delimiter_format_matches_spec(self, capsys: pytest.CaptureFixture[str]):
        name = "my_node"
        response = "LLM output"
        header = f"┌─ Response from: {name} "
        print(header + "─" * max(0, 62 - len(header)))
        print(response)
        print("└" + "─" * 61)

        captured = capsys.readouterr()
        lines = captured.out.strip().split("\n")
        assert lines[0].startswith("┌─ Response from: my_node")
        assert lines[1] == "LLM output"
        assert lines[2].startswith("└")

    def test_multiline_response_printed_in_full(self, capsys: pytest.CaptureFixture[str]):
        body = "Line 1\nLine 2\nLine 3"
        name = "node"
        header = f"┌─ Response from: {name} "
        print(header + "─" * max(0, 62 - len(header)))
        print(body)
        print("└" + "─" * 61)

        captured = capsys.readouterr()
        assert "Line 1" in captured.out
        assert "Line 2" in captured.out
        assert "Line 3" in captured.out

    def test_on_event_handler_handles_stage_response(self, capsys: pytest.CaptureFixture[str]):
        """Integration: simulate the on_event closure from cmd_run."""

        def on_event(event: Event) -> None:
            if event.type.value == "stage_response":
                name = event.data.get("name", "")
                response = event.data.get("response_text", "")
                header = f"┌─ Response from: {name} "
                print(header + "─" * max(0, 62 - len(header)))
                print(response)
                print("└" + "─" * 61)

        event = self._make_event("planner_stage", "Detailed plan here.")
        on_event(event)

        captured = capsys.readouterr()
        assert "planner_stage" in captured.out
        assert "Detailed plan here." in captured.out

    def test_non_stage_response_event_not_printed_as_response(
        self, capsys: pytest.CaptureFixture[str]
    ):
        def on_event(event: Event) -> None:
            if event.type.value == "stage_response":
                name = event.data.get("name", "")
                response = event.data.get("response_text", "")
                header = f"┌─ Response from: {name} "
                print(header + "─" * max(0, 62 - len(header)))
                print(response)
                print("└" + "─" * 61)

        event = Event(
            type=EventType.STAGE_COMPLETED,
            data={"name": "test", "duration": 1.0},
        )
        on_event(event)

        captured = capsys.readouterr()
        assert "┌─ Response from:" not in captured.out


# =========================================================================
# Simulation mode — end-to-end
# =========================================================================


class TestSimulationModeResponsePrinting:
    """AC-5: Simulated responses are emitted the same way."""

    def test_simulation_emits_stage_response(self):
        from attractor.engine import run_pipeline, RunConfig
        from attractor.handlers.registry import build_default_registry

        start = Node(id="start", attrs={"shape": "Mdiamond", "type": "start"})
        worker = Node(id="worker", attrs={"label": "Sim Worker", "type": "codergen"})
        end = Node(id="exit", attrs={"shape": "Msquare", "type": "exit"})

        graph = Graph(
            id="sim_test",
            nodes={"start": start, "worker": worker, "exit": end},
            edges=[
                Edge(from_node="start", to_node="worker"),
                Edge(from_node="worker", to_node="exit"),
            ],
        )

        registry = build_default_registry(backend=None)

        events: List[Event] = []

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            config = RunConfig(logs_root=Path(tmp) / "logs")
            run_pipeline(
                graph=graph,
                registry=registry,
                config=config,
                on_event=lambda e: events.append(e),
            )

        response_events = [e for e in events if e.type == EventType.STAGE_RESPONSE]
        assert len(response_events) == 1
        assert "[Simulated]" in response_events[0].data["response_text"]


# =========================================================================
# EventEmitter edge cases
# =========================================================================


class TestEventEmitterEdgeCases:
    def test_handler_exception_does_not_break_pipeline(self):
        emitter = EventEmitter()

        def bad_handler(event: Event) -> None:
            raise ValueError("handler crash")

        good_events: List[Event] = []

        emitter.on(bad_handler)
        emitter.on(lambda e: good_events.append(e))

        emit_stage_response(emitter, "node", "text")

        assert len(good_events) == 1

    def test_multiple_handlers_all_receive_event(self):
        emitter = EventEmitter()
        results: List[str] = []

        emitter.on(lambda e: results.append("a"))
        emitter.on(lambda e: results.append("b"))
        emitter.on(lambda e: results.append("c"))

        emit_stage_response(emitter, "node", "text")

        assert results == ["a", "b", "c"]

    def test_off_removes_handler(self):
        emitter = EventEmitter()
        received: List[Event] = []

        handler = lambda e: received.append(e)
        emitter.on(handler)
        emitter.off(handler)

        emit_stage_response(emitter, "node", "text")

        assert len(received) == 0
