"""HTTP server mode for Attractor pipeline engine.

Exposes the pipeline engine as a REST API with SSE for real-time events.

Endpoints:
    POST   /pipelines                       - Start a pipeline
    GET    /pipelines/{id}                  - Get pipeline status
    GET    /pipelines/{id}/events           - SSE stream of events
    POST   /pipelines/{id}/cancel          - Cancel a pipeline
    GET    /pipelines/{id}/graph            - Get graph info
    GET    /pipelines/{id}/questions        - Get pending human questions
    POST   /pipelines/{id}/questions/{qid}/answer - Submit answer
    GET    /pipelines/{id}/checkpoint       - Get checkpoint state
    GET    /pipelines/{id}/context          - Get context state
"""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from flask import Flask, Response, jsonify, request, stream_with_context
    FLASK_AVAILABLE = True
except ImportError:
    FLASK_AVAILABLE = False


from .events import Event, EventEmitter, EventType
from .models import Answer, AnswerValue, Context, Option, Question, QuestionType


# ---------------------------------------------------------------------------
# Pipeline run state
# ---------------------------------------------------------------------------

@dataclass
class PipelineRun:
    run_id: str
    name: str
    goal: str
    status: str = "running"      # running, completed, failed, cancelled
    outcome: str = ""
    start_time: float = field(default_factory=time.time)
    end_time: Optional[float] = None
    events: List[Dict] = field(default_factory=list)
    pending_questions: Dict[str, Question] = field(default_factory=dict)
    answer_queues: Dict[str, queue.Queue] = field(default_factory=dict)
    event_subscribers: List[queue.Queue] = field(default_factory=list)
    thread: Optional[threading.Thread] = None
    context: Optional[Context] = None
    logs_root: Optional[Path] = None
    _lock: threading.Lock = field(default_factory=threading.Lock)


# ---------------------------------------------------------------------------
# Server state
# ---------------------------------------------------------------------------

_runs: Dict[str, PipelineRun] = {}
_runs_lock = threading.Lock()


def _get_run(run_id: str) -> Optional[PipelineRun]:
    with _runs_lock:
        return _runs.get(run_id)


def _create_app() -> "Flask":
    if not FLASK_AVAILABLE:
        raise ImportError("Flask is required for HTTP server mode. Install it with: pip install flask")

    app = Flask(__name__)

    @app.route("/pipelines", methods=["POST"])
    def create_pipeline():
        data = request.get_json(force=True)
        dot_source = data.get("dot_source", "")
        logs_dir = data.get("logs_dir")
        request_goal = data.get("goal", "")

        if not dot_source:
            return jsonify({"error": "dot_source is required"}), 400

        run_id = str(uuid.uuid4())[:8]

        try:
            from .transforms import VariableExpansionTransform, prepare_pipeline
            from .validator import Severity
            graph, diagnostics = prepare_pipeline(dot_source)
            errors = [d for d in diagnostics if d.severity == Severity.ERROR]
            if errors:
                return jsonify({
                    "error": "Validation failed",
                    "diagnostics": [str(d) for d in errors],
                }), 422
        except Exception as exc:
            return jsonify({"error": f"Parse error: {exc}"}), 422

        if request_goal is not None and str(request_goal).strip():
            graph.attrs["goal"] = str(request_goal)

        if not str(graph.goal).strip():
            return jsonify({"error": "No goal specified. Provide goal in request body."}), 400

        graph = VariableExpansionTransform().apply(graph)

        logs_root = Path(logs_dir) / run_id if logs_dir else Path(f"attractor_runs/{run_id}")
        ctx = Context()
        run = PipelineRun(
            run_id=run_id,
            name=graph.label,
            goal=graph.goal,
            context=ctx,
            logs_root=logs_root,
        )

        with _runs_lock:
            _runs[run_id] = run

        # Build a CallbackInterviewer that uses the HTTP question/answer mechanism
        from .interviewer import CallbackInterviewer

        def http_ask(question: Question) -> Answer:
            qid = str(uuid.uuid4())[:8]
            with run._lock:
                run.pending_questions[qid] = question
                q: queue.Queue = queue.Queue()
                run.answer_queues[qid] = q

            _push_event(run, EventType.INTERVIEW_STARTED, {
                "question_id": qid,
                "question": question.text,
                "stage": question.stage,
                "options": [{"key": o.key, "label": o.label} for o in question.options],
            })

            timeout = question.timeout_seconds or 300
            try:
                answer = q.get(timeout=timeout)
                return answer
            except queue.Empty:
                return Answer(value=AnswerValue.TIMEOUT)

        from .backends.cursor_cli import CursorCLIBackend
        backend = CursorCLIBackend()

        from .handlers.registry import build_default_registry
        from .engine import RunConfig, run_pipeline

        registry = build_default_registry(
            backend=backend,
            interviewer=CallbackInterviewer(http_ask),
        )

        def _run_thread():
            try:
                run_config = RunConfig(logs_root=logs_root, run_id=run_id)
                outcome = run_pipeline(
                    graph=graph,
                    context=ctx,
                    registry=registry,
                    config=run_config,
                    on_event=lambda e: _push_event(run, e.type, e.data),
                )
                with run._lock:
                    run.status = "completed"
                    run.outcome = outcome.status.value
                    run.end_time = time.time()
            except Exception as exc:
                with run._lock:
                    run.status = "failed"
                    run.outcome = "fail"
                    run.end_time = time.time()
            finally:
                _notify_subscribers(run, None)  # Signal SSE stream end

        t = threading.Thread(target=_run_thread, daemon=True)
        run.thread = t
        t.start()

        return jsonify({"run_id": run_id, "status": "running"}), 201

    @app.route("/pipelines/<run_id>", methods=["GET"])
    def get_pipeline(run_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404
        return jsonify({
            "run_id": run.run_id,
            "name": run.name,
            "goal": run.goal,
            "status": run.status,
            "outcome": run.outcome,
            "start_time": run.start_time,
            "end_time": run.end_time,
        })

    @app.route("/pipelines/<run_id>/events")
    def pipeline_events(run_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404

        event_queue: queue.Queue = queue.Queue()
        with run._lock:
            # Send buffered events first
            for event in run.events:
                event_queue.put(event)
            run.event_subscribers.append(event_queue)

        def generate():
            try:
                while True:
                    try:
                        event = event_queue.get(timeout=30)
                        if event is None:
                            break
                        yield f"data: {json.dumps(event)}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
            finally:
                with run._lock:
                    try:
                        run.event_subscribers.remove(event_queue)
                    except ValueError:
                        pass

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.route("/pipelines/<run_id>/cancel", methods=["POST"])
    def cancel_pipeline(run_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404
        with run._lock:
            run.status = "cancelled"
        return jsonify({"status": "cancelled"})

    @app.route("/pipelines/<run_id>/questions", methods=["GET"])
    def get_questions(run_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404
        with run._lock:
            questions = {
                qid: {
                    "id": qid,
                    "text": q.text,
                    "type": q.type.value,
                    "options": [{"key": o.key, "label": o.label} for o in q.options],
                    "stage": q.stage,
                }
                for qid, q in run.pending_questions.items()
            }
        return jsonify({"questions": questions})

    @app.route("/pipelines/<run_id>/questions/<question_id>/answer", methods=["POST"])
    def answer_question(run_id, question_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404

        data = request.get_json(force=True)
        selected_key = data.get("key", "")
        text = data.get("text", "")

        with run._lock:
            q = run.pending_questions.pop(question_id, None)
            answer_queue = run.answer_queues.pop(question_id, None)

        if not q or not answer_queue:
            return jsonify({"error": "Question not found or already answered"}), 404

        selected_opt = None
        for opt in q.options:
            if opt.key.upper() == selected_key.upper():
                selected_opt = opt
                break

        answer = Answer(value=selected_key, selected_option=selected_opt, text=text)
        answer_queue.put(answer)

        return jsonify({"status": "answered"})

    @app.route("/pipelines/<run_id>/checkpoint", methods=["GET"])
    def get_checkpoint(run_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404
        if not run.logs_root:
            return jsonify({"error": "No logs root configured"}), 404
        checkpoint_path = run.logs_root / "checkpoint.json"
        if not checkpoint_path.exists():
            return jsonify({"error": "No checkpoint saved yet"}), 404
        return jsonify(json.loads(checkpoint_path.read_text()))

    @app.route("/pipelines/<run_id>/context", methods=["GET"])
    def get_context(run_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404
        if not run.context:
            return jsonify({}), 200
        return jsonify(run.context.snapshot())

    @app.route("/pipelines/<run_id>/graph", methods=["GET"])
    def get_graph(run_id):
        run = _get_run(run_id)
        if not run:
            return jsonify({"error": "Not found"}), 404
        return jsonify({"name": run.name, "goal": run.goal, "run_id": run.run_id})

    return app


def _push_event(run: PipelineRun, event_type: Any, data: dict) -> None:
    event = {
        "type": str(event_type),
        "timestamp": time.time(),
        "data": data,
    }
    with run._lock:
        run.events.append(event)
        for q in list(run.event_subscribers):
            try:
                q.put_nowait(event)
            except Exception:
                pass


def _notify_subscribers(run: PipelineRun, sentinel: Any) -> None:
    with run._lock:
        for q in list(run.event_subscribers):
            try:
                q.put_nowait(sentinel)
            except Exception:
                pass


def create_server(host: str = "127.0.0.1", port: int = 8080) -> "Flask":
    """Create and return the Flask app."""
    return _create_app()


def serve(host: str = "127.0.0.1", port: int = 8080, debug: bool = False) -> None:
    """Start the HTTP server."""
    app = _create_app()
    print(f"Attractor HTTP server running at http://{host}:{port}")
    app.run(host=host, port=port, debug=debug, threaded=True)
