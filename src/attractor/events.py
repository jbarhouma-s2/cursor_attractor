"""Event system for the Attractor pipeline engine."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Callable, Dict, List, Optional


class EventType(str, Enum):
    # Pipeline lifecycle
    PIPELINE_STARTED = "pipeline_started"
    PIPELINE_COMPLETED = "pipeline_completed"
    PIPELINE_FAILED = "pipeline_failed"

    # Stage lifecycle
    STAGE_STARTED = "stage_started"
    STAGE_COMPLETED = "stage_completed"
    STAGE_FAILED = "stage_failed"
    STAGE_RETRYING = "stage_retrying"

    # Parallel execution
    PARALLEL_STARTED = "parallel_started"
    PARALLEL_BRANCH_STARTED = "parallel_branch_started"
    PARALLEL_BRANCH_COMPLETED = "parallel_branch_completed"
    PARALLEL_COMPLETED = "parallel_completed"

    # Human interaction
    INTERVIEW_STARTED = "interview_started"
    INTERVIEW_COMPLETED = "interview_completed"
    INTERVIEW_TIMEOUT = "interview_timeout"

    # Checkpoints
    CHECKPOINT_SAVED = "checkpoint_saved"

    # LLM response
    STAGE_RESPONSE = "stage_response"

    # General
    LOG = "log"


@dataclass
class Event:
    type: EventType
    timestamp: float = field(default_factory=time.time)
    data: Dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"[{self.type.value}] {self.data}"


EventHandler = Callable[[Event], None]


class EventEmitter:
    """Thread-safe event emitter."""

    def __init__(self) -> None:
        self._handlers: List[EventHandler] = []
        self._lock = threading.Lock()

    def on(self, handler: EventHandler) -> None:
        with self._lock:
            self._handlers.append(handler)

    def off(self, handler: EventHandler) -> None:
        with self._lock:
            try:
                self._handlers.remove(handler)
            except ValueError:
                pass

    def emit(self, event: Event) -> None:
        with self._lock:
            handlers = list(self._handlers)
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                pass  # Don't let handler errors affect pipeline execution

    def emit_type(self, event_type: EventType, **data: Any) -> None:
        self.emit(Event(type=event_type, data=data))


# Convenience functions for emitting well-typed events

def emit_pipeline_started(emitter: EventEmitter, name: str, run_id: str) -> None:
    emitter.emit_type(EventType.PIPELINE_STARTED, name=name, run_id=run_id)


def emit_pipeline_completed(emitter: EventEmitter, duration: float, artifact_count: int = 0) -> None:
    emitter.emit_type(EventType.PIPELINE_COMPLETED, duration=duration, artifact_count=artifact_count)


def emit_pipeline_failed(emitter: EventEmitter, error: str, duration: float) -> None:
    emitter.emit_type(EventType.PIPELINE_FAILED, error=error, duration=duration)


def emit_stage_started(emitter: EventEmitter, name: str, index: int) -> None:
    emitter.emit_type(EventType.STAGE_STARTED, name=name, index=index)


def emit_stage_completed(emitter: EventEmitter, name: str, index: int, duration: float) -> None:
    emitter.emit_type(EventType.STAGE_COMPLETED, name=name, index=index, duration=duration)


def emit_stage_failed(emitter: EventEmitter, name: str, index: int, error: str, will_retry: bool) -> None:
    emitter.emit_type(EventType.STAGE_FAILED, name=name, index=index, error=error, will_retry=will_retry)


def emit_stage_retrying(emitter: EventEmitter, name: str, index: int, attempt: int, delay: float) -> None:
    emitter.emit_type(EventType.STAGE_RETRYING, name=name, index=index, attempt=attempt, delay=delay)


def emit_stage_response(emitter: EventEmitter, name: str, response_text: str) -> None:
    emitter.emit_type(EventType.STAGE_RESPONSE, name=name, response_text=response_text)


def emit_checkpoint_saved(emitter: EventEmitter, node_id: str) -> None:
    emitter.emit_type(EventType.CHECKPOINT_SAVED, node_id=node_id)
