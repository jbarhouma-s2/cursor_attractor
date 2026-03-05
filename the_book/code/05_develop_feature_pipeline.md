# develop_feature Pipeline

A self-correcting software development pipeline shipped in `develop_feature/`.
Given a feature request, it plans, implements, reviews, documents, tests, and
loops until the feature passes.

The pipeline leaves `graph.goal` blank in the DOT file so the CLI or server can
inject the user-provided feature goal at run time. `$goal` expansion then
reflects the resolved value.

## Flow

```
planner → housekeeping → implementer → reviewer
                              ↑               │
                              │  REVISE (≤7)  ↓
                              └── revise_gate ──→ give_up
                                       │ APPROVE
                                       ↓
                                  documenter
                                  /         \
                         FEATURE_CHANGE    TEST_CHANGE
                         (write tests)         │
                              │                ↓
                              └──────→  tester
                                       /      \
                                     pass    fail
                                      │        │
                                   finish   planner (loop)
```

## Key nodes

| Node | Handler | Role |
|---|---|---|
| `planner_llm` | LLM | Interviews user, writes `spec.md` |
| `implementer` | LLM | Implements / revises / writes tests (auto-detected) |
| `reviewer` | LLM | Diffs the commit, writes `verdict.txt` |
| `documenter` | LLM | Writes `change_summary.md` + `change_type.txt` |
| `tester` | shell | Runs the test suite |
| `revise_gate` | shell | Increments revision counter; fails after 7 attempts |

## Implementer modes

| Condition | Mode |
|---|---|
| `review_notes.md` exists | REVISE — fix listed issues |
| `change_summary.md` exists, no `review_notes.md` | TESTS — write tests |
| Neither | IMPLEMENT — implement from scratch |

## Shared state files

All coordination uses plain files in the working directory: `spec.md`,
`verdict.txt`, `review_notes.md`, `change_summary.md`, `change_type.txt`,
`test_results.txt`, `.revise_count`. The `reset_state` node deletes stale
artifacts between cycles.
