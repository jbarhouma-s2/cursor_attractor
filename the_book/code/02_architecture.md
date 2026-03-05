# Architecture

## Processing pipeline

```
DOT source → Parser → Transforms → Validator → Engine (execute loop)
```

1. **Parser** (`parser.py`) — hand-written lexer + recursive-descent parser
   that converts DOT source into an in-memory `Graph` of `Node` and `Edge`
   dataclasses.
2. **Transforms** (`transforms.py`) — two AST passes run before validation:
   - `VariableExpansionTransform` — replaces `$goal` in prompts/labels.
   - `StylesheetApplicationTransform` — applies CSS-like `model_stylesheet`
     rules (selectors: `*`, `.class`, `#id`; properties: `llm_model`,
     `reasoning_effort`, etc.).
3. **Validator** (`validator.py`) — structural lint rules (exactly one start
   node, reachable exit, valid shapes, etc.). Produces a list of `Diagnostic`
   objects with severity ERROR / WARNING / INFO.
4. **Engine** (`engine.py`) — the core execution loop. Walks the graph from the
   start node, dispatches each node to the appropriate `Handler`, selects the
   next edge based on the `Outcome`, saves checkpoints, and emits events.

## Handler registry

`HandlerRegistry` maps DOT node shapes (and explicit `type` attributes) to
handler instances. Resolution order: explicit type → shape-based lookup →
default handler (codergen).

| Shape | Handler type | Purpose |
|---|---|---|
| `Mdiamond` | `start` | Entry point (no-op) |
| `Msquare` | `exit` | Exit point (checks goal gates) |
| `box` (default) | `codergen` | LLM task via Cursor CLI |
| `hexagon` | `wait.human` | Human approval / choice gate |
| `diamond` | `conditional` | Conditional routing |
| `component` | `parallel` | Parallel fan-out |
| `tripleoctagon` | `parallel.fan_in` | Parallel fan-in |
| `parallelogram` | `tool` | Shell command execution |
| `house` | `stack.manager_loop` | Child pipeline supervisor |

## Edge selection

After a node executes, the engine picks the next edge in priority order:

1. Condition-matching edges (evaluated by `conditions.py`).
2. Preferred label match (from the `Outcome`).
3. Suggested next IDs.
4. Highest weight among unconditional edges (lexical tiebreak).

## Data models (`models.py`)

- **`Graph`**, **`Node`**, **`Edge`** — the pipeline graph.
- **`Outcome`** — result of executing a node: status, preferred label,
  context updates, response text, failure reason.
- **`Context`** — thread-safe key-value store shared across stages.
- **`Checkpoint`** — serializable snapshot for resume-after-crash.
- **`ArtifactStore`** — in-memory (or file-backed above 100 KB) artifact
  storage.

## Event system (`events.py`)

`EventEmitter` dispatches typed `Event` objects to registered handlers.
Event types cover the full lifecycle: pipeline start/complete/fail, stage
start/complete/fail/retrying, `stage_response` (LLM reply text), parallel
branch events, interview events, and checkpoint saves. The CLI prints a
bordered box for `stage_response` events so operators can read LLM output
inline.
