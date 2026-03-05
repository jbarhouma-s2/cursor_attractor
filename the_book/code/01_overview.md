# Attractor — Overview

Attractor is a DOT-based pipeline runner that orchestrates multi-stage AI
workflows using directed graphs defined in Graphviz DOT syntax. Each node in the
graph represents a task (LLM call, human gate, shell command, conditional
branch, parallel fan-out) and edges define flow and routing between them.

All LLM calls are routed through the **Cursor CLI** (`agent -p --force "..."`)
via subprocess. Attractor itself contains no model logic — it only orchestrates
which prompts to send and in what order.

## Key properties

- **Declarative**: pipelines are `.dot` files; no Python needed to define a workflow.
- **Resumable**: checkpoint state is saved after every node for crash recovery.
- **Human-in-the-loop**: hexagon-shaped nodes block until a human selects an
  option from the outgoing edges.
- **Observable**: a typed event system (`EventEmitter`) streams lifecycle events
  — including LLM response text — to the CLI or an HTTP SSE endpoint.

## Tech stack

- Python >= 3.11, packaged with Hatchling.
- Flask for the optional HTTP server.
- No other runtime dependencies.
