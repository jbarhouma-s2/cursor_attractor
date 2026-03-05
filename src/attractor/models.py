"""Core data models for the Attractor pipeline engine."""

from __future__ import annotations

import json
import time
import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class StageStatus(str, Enum):
    SUCCESS = "success"
    FAIL = "fail"
    PARTIAL_SUCCESS = "partial_success"
    RETRY = "retry"
    SKIPPED = "skipped"


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class QuestionType(str, Enum):
    YES_NO = "yes_no"
    MULTIPLE_CHOICE = "multiple_choice"
    FREEFORM = "freeform"
    CONFIRMATION = "confirmation"


class AnswerValue(str, Enum):
    YES = "yes"
    NO = "no"
    SKIPPED = "skipped"
    TIMEOUT = "timeout"


# ---------------------------------------------------------------------------
# Graph structures
# ---------------------------------------------------------------------------

@dataclass
class Node:
    id: str
    attrs: Dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.attrs.get("label", self.id)

    @property
    def shape(self) -> str:
        return self.attrs.get("shape", "box")

    @property
    def type(self) -> str:
        return self.attrs.get("type", "")

    @property
    def prompt(self) -> str:
        return self.attrs.get("prompt", "")

    @property
    def max_retries(self) -> int:
        return int(self.attrs.get("max_retries", 0))

    @property
    def goal_gate(self) -> bool:
        v = self.attrs.get("goal_gate", False)
        if isinstance(v, bool):
            return v
        return str(v).lower() == "true"

    @property
    def retry_target(self) -> str:
        return self.attrs.get("retry_target", "")

    @property
    def fallback_retry_target(self) -> str:
        return self.attrs.get("fallback_retry_target", "")

    @property
    def fidelity(self) -> str:
        return self.attrs.get("fidelity", "")

    @property
    def thread_id(self) -> str:
        return self.attrs.get("thread_id", "")

    @property
    def timeout(self) -> Optional[str]:
        return self.attrs.get("timeout")

    @property
    def llm_model(self) -> str:
        return self.attrs.get("llm_model", "")

    @property
    def llm_provider(self) -> str:
        return self.attrs.get("llm_provider", "")

    @property
    def reasoning_effort(self) -> str:
        return self.attrs.get("reasoning_effort", "high")

    @property
    def auto_status(self) -> bool:
        v = self.attrs.get("auto_status", False)
        if isinstance(v, bool):
            return v
        return str(v).lower() == "true"

    @property
    def allow_partial(self) -> bool:
        v = self.attrs.get("allow_partial", False)
        if isinstance(v, bool):
            return v
        return str(v).lower() == "true"

    @property
    def classes(self) -> List[str]:
        raw = self.attrs.get("class", "")
        if not raw:
            return []
        return [c.strip() for c in raw.split(",") if c.strip()]


@dataclass
class Edge:
    from_node: str
    to_node: str
    attrs: Dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.attrs.get("label", "")

    @property
    def condition(self) -> str:
        return self.attrs.get("condition", "")

    @property
    def weight(self) -> int:
        return int(self.attrs.get("weight", 0))

    @property
    def fidelity(self) -> str:
        return self.attrs.get("fidelity", "")

    @property
    def thread_id(self) -> str:
        return self.attrs.get("thread_id", "")

    @property
    def loop_restart(self) -> bool:
        v = self.attrs.get("loop_restart", False)
        if isinstance(v, bool):
            return v
        return str(v).lower() == "true"


@dataclass
class Graph:
    id: str = "Pipeline"
    nodes: Dict[str, Node] = field(default_factory=dict)
    edges: List[Edge] = field(default_factory=list)
    attrs: Dict[str, Any] = field(default_factory=dict)

    @property
    def goal(self) -> str:
        return self.attrs.get("goal", "")

    @property
    def label(self) -> str:
        return self.attrs.get("label", self.id)

    @property
    def model_stylesheet(self) -> str:
        return self.attrs.get("model_stylesheet", "")

    @property
    def default_max_retry(self) -> int:
        return int(self.attrs.get("default_max_retry", 50))

    @property
    def retry_target(self) -> str:
        return self.attrs.get("retry_target", "")

    @property
    def fallback_retry_target(self) -> str:
        return self.attrs.get("fallback_retry_target", "")

    @property
    def default_fidelity(self) -> str:
        return self.attrs.get("default_fidelity", "")

    def outgoing_edges(self, node_id: str) -> List[Edge]:
        return [e for e in self.edges if e.from_node == node_id]

    def incoming_edges(self, node_id: str) -> List[Edge]:
        return [e for e in self.edges if e.to_node == node_id]

    def is_start_node(self, node: Node) -> bool:
        return (
            node.shape == "Mdiamond"
            or node.attrs.get("type") == "start"
            or node.id.lower() == "start"
        )

    def is_exit_node(self, node: Node) -> bool:
        return (
            node.shape == "Msquare"
            or node.attrs.get("type") == "exit"
            or node.id.lower() in ("exit", "end")
        )

    def find_start_node(self) -> Optional[Node]:
        # Prefer explicit shape
        for node in self.nodes.values():
            if node.shape == "Mdiamond":
                return node
        # Fall back to id matching
        for node in self.nodes.values():
            if node.id.lower() == "start":
                return node
        return None

    def find_exit_nodes(self) -> List[Node]:
        results = []
        for node in self.nodes.values():
            if node.shape == "Msquare" or node.id.lower() in ("exit", "end"):
                results.append(node)
        return results


# ---------------------------------------------------------------------------
# Outcome
# ---------------------------------------------------------------------------

@dataclass
class Outcome:
    status: StageStatus = StageStatus.SUCCESS
    preferred_label: str = ""
    suggested_next_ids: List[str] = field(default_factory=list)
    context_updates: Dict[str, Any] = field(default_factory=dict)
    notes: str = ""
    failure_reason: str = ""
    response_text: str = ""

    def to_dict(self) -> dict:
        return {
            "outcome": self.status.value,
            "preferred_next_label": self.preferred_label,
            "suggested_next_ids": self.suggested_next_ids,
            "context_updates": self.context_updates,
            "notes": self.notes,
            "failure_reason": self.failure_reason,
            "response_text": self.response_text,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Outcome":
        status_str = data.get("outcome", "success")
        try:
            status = StageStatus(status_str)
        except ValueError:
            status = StageStatus.FAIL
        return cls(
            status=status,
            preferred_label=data.get("preferred_next_label", ""),
            suggested_next_ids=data.get("suggested_next_ids", []),
            context_updates=data.get("context_updates", {}),
            notes=data.get("notes", ""),
            failure_reason=data.get("failure_reason", ""),
            response_text=data.get("response_text", ""),
        )


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------

class Context:
    """Thread-safe key-value store shared across all pipeline stages."""

    def __init__(self) -> None:
        self._values: Dict[str, Any] = {}
        self._lock = threading.RLock()
        self._logs: List[str] = []

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._values[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._values.get(key, default)

    def get_string(self, key: str, default: str = "") -> str:
        value = self.get(key)
        if value is None:
            return default
        return str(value)

    def append_log(self, entry: str) -> None:
        with self._lock:
            self._logs.append(entry)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._values)

    def clone(self) -> "Context":
        with self._lock:
            new_ctx = Context()
            new_ctx._values = dict(self._values)
            new_ctx._logs = list(self._logs)
            return new_ctx

    def apply_updates(self, updates: Dict[str, Any]) -> None:
        with self._lock:
            self._values.update(updates)

    @property
    def logs(self) -> List[str]:
        with self._lock:
            return list(self._logs)


# ---------------------------------------------------------------------------
# Checkpoint
# ---------------------------------------------------------------------------

@dataclass
class Checkpoint:
    timestamp: float = field(default_factory=time.time)
    current_node: str = ""
    completed_nodes: List[str] = field(default_factory=list)
    node_retries: Dict[str, int] = field(default_factory=dict)
    context_values: Dict[str, Any] = field(default_factory=dict)
    logs: List[str] = field(default_factory=list)

    def save(self, path: Path) -> None:
        data = {
            "timestamp": self.timestamp,
            "current_node": self.current_node,
            "completed_nodes": self.completed_nodes,
            "node_retries": self.node_retries,
            "context": self.context_values,
            "logs": self.logs,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, default=str))

    @classmethod
    def load(cls, path: Path) -> "Checkpoint":
        data = json.loads(path.read_text())
        return cls(
            timestamp=data.get("timestamp", 0.0),
            current_node=data.get("current_node", ""),
            completed_nodes=data.get("completed_nodes", []),
            node_retries=data.get("node_retries", {}),
            context_values=data.get("context", {}),
            logs=data.get("logs", []),
        )


# ---------------------------------------------------------------------------
# Artifact store
# ---------------------------------------------------------------------------

FILE_BACKING_THRESHOLD = 100 * 1024  # 100 KB


@dataclass
class ArtifactInfo:
    id: str
    name: str
    size_bytes: int
    stored_at: float
    is_file_backed: bool


class ArtifactStore:
    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self._artifacts: Dict[str, Tuple[ArtifactInfo, Any]] = {}
        self._lock = threading.RLock()
        self.base_dir = base_dir

    def store(self, artifact_id: str, name: str, data: Any) -> ArtifactInfo:
        raw = json.dumps(data, default=str).encode()
        size = len(raw)
        is_file_backed = size > FILE_BACKING_THRESHOLD and self.base_dir is not None

        if is_file_backed:
            artifacts_dir = self.base_dir / "artifacts"
            artifacts_dir.mkdir(parents=True, exist_ok=True)
            file_path = artifacts_dir / f"{artifact_id}.json"
            file_path.write_bytes(raw)
            stored_data = str(file_path)
        else:
            stored_data = data

        info = ArtifactInfo(
            id=artifact_id,
            name=name,
            size_bytes=size,
            stored_at=time.time(),
            is_file_backed=is_file_backed,
        )
        with self._lock:
            self._artifacts[artifact_id] = (info, stored_data)
        return info

    def retrieve(self, artifact_id: str) -> Any:
        with self._lock:
            if artifact_id not in self._artifacts:
                raise KeyError(f"Artifact not found: {artifact_id}")
            info, data = self._artifacts[artifact_id]
        if info.is_file_backed:
            return json.loads(Path(data).read_bytes())
        return data

    def has(self, artifact_id: str) -> bool:
        with self._lock:
            return artifact_id in self._artifacts

    def list(self) -> List[ArtifactInfo]:
        with self._lock:
            return [info for info, _ in self._artifacts.values()]

    def remove(self, artifact_id: str) -> None:
        with self._lock:
            self._artifacts.pop(artifact_id, None)

    def clear(self) -> None:
        with self._lock:
            self._artifacts.clear()


# ---------------------------------------------------------------------------
# Retry policy
# ---------------------------------------------------------------------------

@dataclass
class BackoffConfig:
    initial_delay_ms: int = 200
    backoff_factor: float = 2.0
    max_delay_ms: int = 60_000
    jitter: bool = True

    def delay_for_attempt(self, attempt: int) -> float:
        import random
        delay = self.initial_delay_ms * (self.backoff_factor ** (attempt - 1))
        delay = min(delay, self.max_delay_ms)
        if self.jitter:
            delay = delay * random.uniform(0.5, 1.5)
        return delay / 1000.0  # return seconds


@dataclass
class RetryPolicy:
    max_attempts: int = 1
    backoff: BackoffConfig = field(default_factory=BackoffConfig)

    @classmethod
    def none(cls) -> "RetryPolicy":
        return cls(max_attempts=1)

    @classmethod
    def standard(cls) -> "RetryPolicy":
        return cls(max_attempts=5, backoff=BackoffConfig(200, 2.0, 60_000, True))

    @classmethod
    def aggressive(cls) -> "RetryPolicy":
        return cls(max_attempts=5, backoff=BackoffConfig(500, 2.0, 60_000, True))

    @classmethod
    def linear(cls) -> "RetryPolicy":
        return cls(max_attempts=3, backoff=BackoffConfig(500, 1.0, 60_000, False))

    @classmethod
    def patient(cls) -> "RetryPolicy":
        return cls(max_attempts=3, backoff=BackoffConfig(2000, 3.0, 60_000, True))


# ---------------------------------------------------------------------------
# Diagnostic
# ---------------------------------------------------------------------------

@dataclass
class Diagnostic:
    rule: str
    severity: Severity
    message: str
    node_id: str = ""
    edge: Optional[Tuple[str, str]] = None
    fix: str = ""

    def __str__(self) -> str:
        parts = [f"[{self.severity.value.upper()}] {self.rule}: {self.message}"]
        if self.node_id:
            parts.append(f"  node: {self.node_id}")
        if self.edge:
            parts.append(f"  edge: {self.edge[0]} -> {self.edge[1]}")
        if self.fix:
            parts.append(f"  fix: {self.fix}")
        return "\n".join(parts)


# ---------------------------------------------------------------------------
# Human-in-the-loop models
# ---------------------------------------------------------------------------

@dataclass
class Option:
    key: str
    label: str


@dataclass
class Question:
    text: str
    type: QuestionType
    options: List[Option] = field(default_factory=list)
    default: Optional[Any] = None
    timeout_seconds: Optional[float] = None
    stage: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Answer:
    value: Any = None  # str or AnswerValue
    selected_option: Optional[Option] = None
    text: str = ""
