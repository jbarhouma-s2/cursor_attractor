"""Tests for interactive goal resolution and goal propagation behavior."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from attractor.cli import cmd_run
from attractor.models import Checkpoint, Edge, Graph, Node, Outcome, StageStatus
from attractor.transforms import VariableExpansionTransform


def _make_args(dot_file: Path, **overrides: object) -> argparse.Namespace:
    data = {
        "dot_file": str(dot_file),
        "simulate": True,
        "model": None,
        "workspace": None,
        "logs_dir": None,
        "run_id": None,
        "resume": None,
        "auto_approve": False,
        "goal": None,
        "force": False,
        "verbose": False,
        "events": False,
    }
    data.update(overrides)
    return argparse.Namespace(**data)


def _graph(goal: str) -> Graph:
    return Graph(
        id="g",
        attrs={"goal": goal, "label": "Goal Test"},
        nodes={
            "start": Node(id="start", attrs={"shape": "Mdiamond", "type": "start"}),
            "work": Node(
                id="work",
                attrs={
                    "type": "codergen",
                    "label": "Implement $goal",
                    "prompt": "Build: $goal",
                    "__attractor_template_label": "Implement $goal",
                    "__attractor_template_prompt": "Build: $goal",
                },
            ),
            "exit": Node(id="exit", attrs={"shape": "Msquare", "type": "exit"}),
        },
        edges=[
            Edge(from_node="start", to_node="work"),
            Edge(from_node="work", to_node="exit"),
        ],
    )


def _stub_cmd_run_dependencies(monkeypatch: pytest.MonkeyPatch, graph: Graph, seen: dict) -> None:
    import attractor.engine as engine_mod
    import attractor.handlers.registry as registry_mod
    import attractor.transforms as transforms_mod

    def fake_prepare_pipeline(_source: str):
        return graph, []

    def fake_run_pipeline(*, graph: Graph, **_kwargs):
        seen["graph"] = graph
        return Outcome(status=StageStatus.SUCCESS)

    monkeypatch.setattr(transforms_mod, "prepare_pipeline", fake_prepare_pipeline)
    monkeypatch.setattr(engine_mod, "run_pipeline", fake_run_pipeline)
    monkeypatch.setattr(registry_mod, "build_default_registry", lambda **_kwargs: object())


class TestCmdRunGoalResolution:
    def test_resume_goal_takes_precedence_over_cli_and_dot(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dot_file = tmp_path / "pipeline.dot"
        dot_file.write_text("digraph x{}", encoding="utf-8")

        checkpoint_path = tmp_path / "checkpoint.json"
        Checkpoint(context_values={"graph.goal": "resume goal"}).save(checkpoint_path)

        graph = _graph("dot goal")
        seen: dict = {}
        _stub_cmd_run_dependencies(monkeypatch, graph, seen)

        rc = cmd_run(
            _make_args(dot_file, resume=str(checkpoint_path), goal="cli goal")
        )

        assert rc == 0
        assert seen["graph"].goal == "resume goal"
        assert seen["graph"].nodes["work"].prompt == "Build: resume goal"
        assert seen["graph"].nodes["work"].label == "Implement resume goal"

    def test_cli_goal_overrides_dot_goal_without_prompt(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dot_file = tmp_path / "pipeline.dot"
        dot_file.write_text("digraph x{}", encoding="utf-8")

        graph = _graph("dot goal")
        seen: dict = {}
        _stub_cmd_run_dependencies(monkeypatch, graph, seen)
        monkeypatch.setattr("builtins.input", lambda _prompt="": pytest.fail("input() should not be called"))

        rc = cmd_run(_make_args(dot_file, goal="cli goal"))

        assert rc == 0
        assert seen["graph"].goal == "cli goal"

    def test_non_empty_dot_goal_runs_without_prompt(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dot_file = tmp_path / "pipeline.dot"
        dot_file.write_text("digraph x{}", encoding="utf-8")

        graph = _graph("dot goal")
        seen: dict = {}
        _stub_cmd_run_dependencies(monkeypatch, graph, seen)
        monkeypatch.setattr("builtins.input", lambda _prompt="": pytest.fail("input() should not be called"))

        rc = cmd_run(_make_args(dot_file))

        assert rc == 0
        assert seen["graph"].goal == "dot goal"

    def test_empty_cli_goal_falls_back_to_prompt(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dot_file = tmp_path / "pipeline.dot"
        dot_file.write_text("digraph x{}", encoding="utf-8")

        graph = _graph("")
        seen: dict = {}
        _stub_cmd_run_dependencies(monkeypatch, graph, seen)
        monkeypatch.setattr("builtins.input", lambda _prompt="": "from prompt")

        rc = cmd_run(_make_args(dot_file, goal=""))

        assert rc == 0
        assert seen["graph"].goal == "from prompt"

    def test_prompt_retries_until_non_whitespace_goal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dot_file = tmp_path / "pipeline.dot"
        dot_file.write_text("digraph x{}", encoding="utf-8")

        graph = _graph("")
        seen: dict = {}
        _stub_cmd_run_dependencies(monkeypatch, graph, seen)

        responses = iter(["   ", "\t", "valid goal"])
        monkeypatch.setattr("builtins.input", lambda _prompt="": next(responses))

        rc = cmd_run(_make_args(dot_file))

        assert rc == 0
        assert seen["graph"].goal == "valid goal"

    def test_auto_approve_without_goal_errors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dot_file = tmp_path / "pipeline.dot"
        dot_file.write_text("digraph x{}", encoding="utf-8")

        graph = _graph("")
        seen: dict = {}
        _stub_cmd_run_dependencies(monkeypatch, graph, seen)

        rc = cmd_run(_make_args(dot_file, auto_approve=True))
        captured = capsys.readouterr()

        assert rc == 1
        assert (
            "Error: No goal specified. Use --goal to provide one in auto-approve mode."
            in captured.err
        )
        assert "graph" not in seen


class TestVariableExpansionReapply:
    def test_reapply_uses_stored_templates_for_prompt_and_label(self) -> None:
        node = Node(
            id="work",
            attrs={
                "prompt": "Build $goal now",
                "label": "Task: $goal",
            },
        )
        graph = Graph(id="g", attrs={"goal": ""}, nodes={"work": node})

        transform = VariableExpansionTransform()
        transform.apply(graph)

        assert node.attrs["prompt"] == "Build $goal now"
        assert node.attrs["label"] == "Task: $goal"
        assert node.attrs["__attractor_template_prompt"] == "Build $goal now"
        assert node.attrs["__attractor_template_label"] == "Task: $goal"

        graph.attrs["goal"] = "first goal"
        transform.apply(graph)
        assert node.attrs["prompt"] == "Build first goal now"
        assert node.attrs["label"] == "Task: first goal"

        graph.attrs["goal"] = "second goal"
        transform.apply(graph)
        assert node.attrs["prompt"] == "Build second goal now"
        assert node.attrs["label"] == "Task: second goal"


class TestServerGoalValidation:
    @staticmethod
    def _dot_with_goal(goal: str) -> str:
        return (
            "digraph test { "
            f'graph [goal="{goal}", label="S"]; '
            "start [shape=Mdiamond]; "
            "done [shape=Msquare]; "
            "start -> done; "
            "}"
        )

    def test_create_pipeline_400_when_goal_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import attractor.server as server_mod

        class FakeThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self) -> None:
                return None

        monkeypatch.setattr(server_mod.threading, "Thread", FakeThread)

        app = server_mod.create_server()
        client = app.test_client()
        response = client.post("/pipelines", json={"dot_source": self._dot_with_goal("")})

        assert response.status_code == 400
        assert "No goal specified" in response.get_json()["error"]

    def test_create_pipeline_accepts_request_goal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import attractor.server as server_mod

        class FakeThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self) -> None:
                return None

        monkeypatch.setattr(server_mod.threading, "Thread", FakeThread)

        app = server_mod.create_server()
        client = app.test_client()

        create_resp = client.post(
            "/pipelines",
            json={"dot_source": self._dot_with_goal(""), "goal": "request goal"},
        )

        assert create_resp.status_code == 201
        run_id = create_resp.get_json()["run_id"]

        status_resp = client.get(f"/pipelines/{run_id}")
        assert status_resp.status_code == 200
        assert status_resp.get_json()["goal"] == "request goal"

    def test_create_pipeline_request_goal_overrides_dot_goal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import attractor.server as server_mod

        class FakeThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self) -> None:
                return None

        monkeypatch.setattr(server_mod.threading, "Thread", FakeThread)

        app = server_mod.create_server()
        client = app.test_client()

        create_resp = client.post(
            "/pipelines",
            json={"dot_source": self._dot_with_goal("dot goal"), "goal": "request goal"},
        )
        assert create_resp.status_code == 201

        run_id = create_resp.get_json()["run_id"]
        status_resp = client.get(f"/pipelines/{run_id}")
        assert status_resp.status_code == 200
        assert status_resp.get_json()["goal"] == "request goal"


def test_develop_feature_dot_defaults_goal_to_empty() -> None:
    dot_file = Path(__file__).resolve().parents[1] / "develop_feature" / "develop_feature.dot"
    source = dot_file.read_text(encoding="utf-8")
    assert 'goal=""' in source
