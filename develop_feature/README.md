# develop_feature

A self-correcting software development pipeline. Give it a feature request; it
plans, implements, reviews, documents, tests, and loops until the feature is
done and passing.

---

## How it works

```
planner (interview) ──► housekeeping ──► implementer ──► reviewer
                                              ▲               │
                                              │  REVISE (≤7)  ▼
                                              └──── revise_gate ──► give_up
                                                        │ APPROVE
                                                        ▼
                                                   documenter
                                                   /          \
                                      FEATURE_CHANGE          TEST_CHANGE
                                      (write tests)               │
                                              │                    ▼
                                              └─────────────►  tester
                                                             /       \
                                                           pass      fail
                                                            │          │
                                                          finish    planner
                                                                    (loop)
```

### Nodes

| Node | Shape | Handler | Role |
|---|---|---|---|
| `planner_llm` | box | LLM agent | Interviews the user, writes `spec.md` |
| `planner_gate` | hexagon | human gate | Confirms spec is ready before implementation |
| `unlock_spec` | parallelogram | shell | `chmod 644 spec.md` |
| `reset_state` | parallelogram | shell | Zeros the revision counter, deletes stale artifacts |
| `lock_spec` | parallelogram | shell | `chmod 444 spec.md` — keeps implementer honest |
| `unlock_for_replan` | parallelogram | shell | Unlocks `spec.md` when tests fail and we loop back |
| `implementer` | box | LLM agent | Implements, revises, or writes tests (mode auto-detected) |
| `reviewer` | box | LLM agent | Diffs the commit, writes `APPROVE`/`REVISE` to `verdict.txt` |
| `check_review` | parallelogram | shell | `grep -q APPROVE verdict.txt` |
| `revise_gate` | parallelogram | shell | Increments revision counter; fails after 7 attempts |
| `documenter` | box | LLM agent | Writes `change_summary.md` + classifies change type |
| `check_doc` | parallelogram | shell | `grep -q FEATURE_CHANGE change_type.txt` |
| `tester` | parallelogram | shell | Runs the test suite, captures output to `test_results.txt` |

### Implementer modes

The implementer reads the working directory to detect its mode:

| Files present | Mode | What it does |
|---|---|---|
| `review_notes.md` exists | **REVISE** | Fix the issues listed in `review_notes.md` |
| `change_summary.md` exists, `review_notes.md` does not | **TESTS** | Write tests for what `change_summary.md` describes |
| Neither | **IMPLEMENT** | Implement the feature from scratch |

### Shared state files

All coordination happens through plain files in the working directory. The
pipeline creates and consumes these:

| File | Written by | Read by | Deleted by |
|---|---|---|---|
| `spec.md` | planner_llm | implementer, reviewer | — (persists; locked during implementation) |
| `verdict.txt` | reviewer | check_review | documenter, reset_state |
| `review_notes.md` | reviewer | implementer | documenter, reset_state |
| `change_summary.md` | documenter | implementer | reset_state |
| `change_type.txt` | documenter | check_doc | reset_state |
| `test_results.txt` | tester | planner_llm | reset_state |
| `.revise_count` | revise_gate | revise_gate | reset_state |

---

## Setup

### 1. Set your test command

Open `develop_feature.dot` and find the `tester` node near the bottom. Replace
`python -m pytest -v` with your project's test command:

```dot
tester [
    shape=parallelogram,
    label="Run tests",
    tool_command="npm test > test_results.txt 2>&1",   // ← change this
    timeout="300s"
]
```

The output is always redirected to `test_results.txt` so the planner can read
it on failure — keep the `> test_results.txt 2>&1` suffix.

### 2. Make sure your project is a git repo

The reviewer and documenter both run `git diff HEAD~1 HEAD`. The implementer
commits after every change. The pipeline assumes it is running inside a git
repository.

---

## Running

From your **project root** (the repo you want to develop in):

```bash
attractor run /path/to/develop_feature/develop_feature.dot \
    --workspace .
```

`--workspace .` points the Cursor agent at your project directory so it can
read and edit your files.

To dry-run the graph structure without making any LLM calls:

```bash
attractor run develop_feature/develop_feature.dot --simulate
```

To validate the DOT file:

```bash
attractor validate develop_feature/develop_feature.dot
```

---

## Revision budget

The `revise_gate` node allows up to **7 revision attempts** per full planner
cycle before routing to `give_up`. The counter resets every time the planner
approves a new spec (i.e. on each `reset_state`), so test failures that trigger
a replan restart the budget from zero.

---

## Customising the goal

The graph `goal` attribute is injected into every LLM prompt via `$goal`. You
can override it at run time by editing the `goal=` line in `develop_feature.dot`
before each run, or by wrapping the pipeline in a parent DOT that passes the
feature request through the `goal` field.
