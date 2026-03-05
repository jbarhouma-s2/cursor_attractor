# Goal Resolution Tests

`tests/test_interactive_goal.py` validates how goals are sourced and propagated
so CLI prompting and server overrides stay consistent. See
`the_book/code/04_cli_and_server.md` and `the_book/code/05_develop_feature_pipeline.md`.

Coverage:
- CLI `cmd_run` goal precedence (resume > `--goal` > DOT `graph.goal`), prompt
  fallback for empty or whitespace input, and auto-approve failure without a
  goal.
- Variable expansion re-applies stored templates so `$goal` updates prompts and
  labels after the final goal is resolved.
- Server `POST /pipelines` rejects missing goals, accepts request goals, and
  lets the request goal override the DOT goal.
- `develop_feature/develop_feature.dot` defaults `graph.goal` to empty so the
  runtime injects the user feature request.
