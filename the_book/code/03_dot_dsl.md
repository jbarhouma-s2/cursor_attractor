# DOT Pipeline DSL

Pipelines are defined as `digraph` blocks in Graphviz DOT syntax. Attractor
parses a strict subset of the language.

## Graph attributes

```dot
graph [
    goal="Description of the pipeline goal",
    label="Display name",
    model_stylesheet="* { reasoning_effort: high; }",
    default_max_retry=50,
    retry_target="node_id",
]
```

`goal` is injected into every LLM prompt via `$goal`. The runtime can override
`graph.goal` (resume checkpoint, CLI `--goal`, or HTTP request body), and the
expansion always uses the resolved goal; if none is available, prompts/labels
keep their original template text. `model_stylesheet` uses CSS-like selectors
(`*`, `.class`, `#id`) to set `llm_model`, `reasoning_effort`, and
`llm_provider` per node.

## Node attributes

```dot
my_node [
    shape=box,
    label="Human-readable name",
    prompt="Instruction for the LLM. Use $goal.",
    goal_gate=true,
    max_retries=3,
    retry_target="other_node",
    timeout="900s",
    llm_model="claude-opus-4-6",
]
```

Shape determines the handler (see Architecture). `goal_gate=true` means the
pipeline cannot exit successfully unless this node succeeded.

## Edge attributes and conditions

```dot
nodeA -> nodeB [condition="outcome=success"]
nodeA -> nodeC [condition="outcome=fail"]
gate -> approve [label="[A] Approve"]
gate -> reject  [label="[R] Reject"]
```

Conditions can use `&&` for AND, and `context.key=value` for context checks.
Edge `label` is used by human gates to derive accelerator keys (e.g. `[A]`).
