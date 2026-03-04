# Attractor

A DOT-based pipeline runner that uses directed graphs (defined in Graphviz DOT syntax) to orchestrate multi-stage AI workflows. Each node in the graph is an AI task (LLM call, human review, conditional branch, parallel fan-out, etc.) and edges define the flow between them.

All LLM calls are routed through the [Cursor CLI](https://cursor.com/docs/cli/headless) (`agent` command).

> Based on the [Attractor NLSpec](https://github.com/strongdm/attractor) by StrongDM.

---

## Prerequisites

### 1. Install Cursor CLI

```bash
curl https://cursor.com/install -fsS | bash
```

Verify installation:
```bash
agent --version
```

### 2. Authenticate

```bash
agent login
# or set CURSOR_API_KEY environment variable
export CURSOR_API_KEY=your_api_key_here
```

### 3. Install Attractor

Create a virtual environment and install in editable mode:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

You'll need to activate the venv once per terminal session (`source .venv/bin/activate`) before using the `attractor` command.

---

## Quick Start

### 1. Create a pipeline

```dot
// my_pipeline.dot
digraph my_pipeline {
    graph [goal="Build a hello world Python script"]
    rankdir=LR

    start     [shape=Mdiamond]
    done      [shape=Msquare]

    plan      [label="Plan", prompt="Plan how to: $goal"]
    implement [label="Implement", prompt="Implement: $goal", goal_gate=true]
    review    [label="Review", prompt="Review the code"]

    start -> plan -> implement -> review -> done
}
```

### 2. Validate it

```bash
attractor validate my_pipeline.dot
```

### 3. Run it

```bash
attractor run my_pipeline.dot
```

All LLM calls will be routed through `agent -p --force "..."`.

---

## CLI Reference

```
attractor run <file.dot>          Run a pipeline
  --simulate / -s                  Simulation mode (no LLM calls)
  --model / -m MODEL               Override LLM model
  --workspace / -w DIR             Set working directory for agent
  --logs-dir DIR                   Directory for run logs and artifacts
  --run-id ID                      Custom run identifier
  --resume PATH                    Resume from checkpoint.json
  --auto-approve                   Auto-approve all human gates
  --verbose / -v                   Show all events
  --force                          Continue even if agent CLI not found

attractor validate <file.dot>     Validate pipeline structure
attractor lint <file.dot>         Alias for validate
attractor render <file.dot>       Render pipeline graph to image (requires Graphviz)
  --format / -f FORMAT             Output format: png, svg, pdf, jpg (default: png)
  --output / -o PATH               Output file path (default: <input>.<format>)
  --open                           Open the rendered image after creating it
attractor show <file.dot>         Show parsed graph structure
attractor serve                   Start HTTP API server
  --host HOST                      Bind host (default: 127.0.0.1)
  --port PORT                      Bind port (default: 8080)
```

---

## DOT Pipeline DSL

Attractor uses a strict subset of Graphviz DOT syntax. Define your pipeline as a `digraph`.

### Node shapes

| Shape | Handler | Description |
|---|---|---|
| `Mdiamond` | `start` | Pipeline entry point (required) |
| `Msquare` | `exit` | Pipeline exit point (required) |
| `box` | `codergen` | LLM task (default) |
| `hexagon` | `wait.human` | Human approval gate |
| `diamond` | `conditional` | Conditional routing |
| `component` | `parallel` | Parallel fan-out |
| `tripleoctagon` | `parallel.fan_in` | Parallel fan-in |
| `parallelogram` | `tool` | Shell command execution |
| `house` | `stack.manager_loop` | Child pipeline supervisor |

### Graph attributes

```dot
graph [
    goal="Description of the pipeline goal",
    label="Display name",
    model_stylesheet="...",
    default_max_retry=50,
    retry_target="node_id",
]
```

### Node attributes

```dot
my_node [
    shape=box,
    label="Human-readable name",
    prompt="Instruction for the LLM. Use $goal for the pipeline goal.",
    goal_gate=true,
    max_retries=3,
    retry_target="other_node",
    timeout="900s",
    llm_model="claude-opus-4-6",
    reasoning_effort="high",
]
```

### Edge attributes

```dot
nodeA -> nodeB [
    label="On success",
    condition="outcome=success",
    weight=10,
]
```

### Condition expressions

```dot
// Route on outcome status
plan -> implement [condition="outcome=success"]
plan -> fix       [condition="outcome=fail"]

// AND conditions
validate -> deploy [condition="outcome=success && context.tests_passed=true"]

// Preferred label routing (from human gate)
gate -> approve [label="[A] Approve"]
gate -> reject  [label="[R] Reject"]
```

### Model stylesheet

Apply LLM configuration to groups of nodes with CSS-like rules:

```dot
graph [
    model_stylesheet="
        * { reasoning_effort: high; }
        .fast { reasoning_effort: low; }
        #critical_node { llm_model: claude-opus-4-6; }
    "
]
```

Selectors: `*` (all), `.class-name`, `#node-id`.
Properties: `llm_model`, `llm_provider`, `reasoning_effort`.

---

## Examples

See the `examples/` directory:

- `hello_world.dot` - Simple linear pipeline
- `branching.dot` - Conditional branching with human review
- `parallel.dot` - Parallel execution with fan-in
- `with_stylesheet.dot` - Model stylesheet usage

Run simulation mode to test pipeline structure without making LLM calls:

```bash
attractor run examples/hello_world.dot --simulate
```

---

## HTTP Server API

Start the server:

```bash
attractor serve --port 8080
```

API endpoints:

| Method | Path | Description |
|---|---|---|
| `POST` | `/pipelines` | Start a pipeline |
| `GET` | `/pipelines/{id}` | Get pipeline status |
| `GET` | `/pipelines/{id}/events` | SSE stream of events |
| `POST` | `/pipelines/{id}/cancel` | Cancel a pipeline |
| `GET` | `/pipelines/{id}/questions` | Get pending human questions |
| `POST` | `/pipelines/{id}/questions/{qid}/answer` | Submit answer |
| `GET` | `/pipelines/{id}/checkpoint` | Get checkpoint state |
| `GET` | `/pipelines/{id}/context` | Get context state |

Start a pipeline:
```bash
curl -X POST http://localhost:8080/pipelines \
  -H "Content-Type: application/json" \
  -d '{"dot_source": "digraph P { ... }"}'
```

Answer a human gate question:
```bash
curl -X POST http://localhost:8080/pipelines/abc123/questions/qid456/answer \
  -H "Content-Type: application/json" \
  -d '{"key": "A"}'
```

---

## Programmatic Usage

```python
from attractor import parse_dot, validate_or_raise, run_pipeline
from attractor.models import Context
from attractor.backends.cursor_cli import CursorCLIBackend
from attractor.handlers.registry import build_default_registry
from attractor.engine import RunConfig
from attractor.transforms import prepare_pipeline

# Parse and prepare the pipeline
graph, diagnostics = prepare_pipeline("""
digraph my_pipeline {
    graph [goal="Hello world"]
    start [shape=Mdiamond]
    done  [shape=Msquare]
    work  [label="Do work", prompt="Do: $goal"]
    start -> work -> done
}
""")

# Build registry with Cursor CLI backend
backend = CursorCLIBackend(model="claude-sonnet-4-5")
registry = build_default_registry(backend=backend)

# Run the pipeline
outcome = run_pipeline(
    graph=graph,
    registry=registry,
    config=RunConfig(logs_root="./my_run_logs"),
    on_event=lambda e: print(e),
)

print(f"Status: {outcome.status}")
```

---

## How It Works

1. **Parse** - Read the `.dot` file and produce an in-memory graph model
2. **Transform** - Apply variable expansion (`$goal`) and model stylesheet
3. **Validate** - Check graph structure (lint rules)
4. **Execute** - Traverse from start node, running handlers at each node
5. **LLM calls** - Each `codergen` node calls `agent -p --force "prompt"` via subprocess
6. **Edge selection** - After each node, select the next edge using conditions/labels/weights
7. **Checkpoint** - Save state after each node for crash recovery

The Cursor CLI (`agent`) handles all authentication, model selection, tool use, and file modifications. Attractor just orchestrates which prompts to send and in what order.

---

## Run Directory Structure

Each pipeline run creates:

```
attractor_runs/{run_id}/
    checkpoint.json      # Serialized state after each node
    manifest.json        # Pipeline metadata
    {node_id}/
        prompt.md        # Rendered prompt sent to LLM
        response.md      # LLM response
        status.json      # Node execution outcome
    artifacts/
        {id}.json        # File-backed artifacts
```
