# CLI and HTTP Server

## CLI commands

```
attractor run <file.dot>      Run a pipeline
  --simulate / -s              Dry-run (no LLM calls)
  --model / -m MODEL           Override LLM model
  --workspace / -w DIR         Working directory for agent
  --resume PATH                Resume from checkpoint.json
  --goal TEXT                  Override pipeline goal for this run
  --auto-approve               Auto-approve all human gates
  --verbose / -v               Show all events

attractor validate <file.dot> Validate pipeline structure
attractor lint <file.dot>     Alias for validate
attractor render <file.dot>   Render graph to image (requires Graphviz)
attractor show <file.dot>     Print parsed graph structure
attractor serve               Start HTTP API server
```

Goal handling: the CLI resolves the goal from a resume checkpoint, `--goal`, or
the DOT `graph.goal`. If none is set, it prompts for a non-empty goal unless
`--auto-approve` is enabled, in which case the run fails without a goal. After
the goal is resolved, variable expansion is re-applied so `$goal` in prompts and
labels matches the final value.

During a run, the CLI prints stage lifecycle events by default. When a stage
produces LLM response text, `render_stage_response(event)` formats it into a
bordered box (`┌─ Response from: <name> ─...`) and the `on_event` handler
prints the result. The rendering is a standalone function so tests can exercise
the production code path directly.

## HTTP server

Flask-based, started with `attractor serve`. Endpoints:

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/pipelines` | Start a pipeline (accepts `dot_source` JSON, optional `goal`) |
| `GET` | `/pipelines/{id}` | Get pipeline status |
| `GET` | `/pipelines/{id}/events` | SSE event stream |
| `POST` | `/pipelines/{id}/cancel` | Cancel a pipeline |
| `GET/POST` | `/pipelines/{id}/questions/...` | Human gate interaction |

If neither the request `goal` nor the DOT `graph.goal` is set, the server
returns a 400 error asking for a goal.
