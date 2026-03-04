"""Condition expression evaluator for Attractor edge routing.

Grammar:
    ConditionExpr  ::= Clause ( '&&' Clause )*
    Clause         ::= Key Operator Literal
    Key            ::= 'outcome' | 'preferred_label' | 'context.' Path | identifier
    Operator       ::= '=' | '!='
    Literal        ::= quoted string | unquoted token
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .models import Context, Outcome


def resolve_key(key: str, outcome: "Outcome", context: "Context") -> str:
    """Resolve a condition key to a string value."""
    key = key.strip()

    if key == "outcome":
        return outcome.status.value

    if key == "preferred_label":
        return outcome.preferred_label or ""

    if key.startswith("context."):
        ctx_key = key[len("context."):]
        value = context.get(ctx_key)
        if value is not None:
            return str(value)
        # Also try the full key
        value = context.get(key)
        if value is not None:
            return str(value)
        return ""

    # Direct context lookup
    value = context.get(key)
    if value is not None:
        return str(value)
    return ""


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if (s.startswith('"') and s.endswith('"')) or \
       (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    return s


def evaluate_clause(clause: str, outcome: "Outcome", context: "Context") -> bool:
    """Evaluate a single condition clause."""
    clause = clause.strip()
    if not clause:
        return True

    if "!=" in clause:
        idx = clause.index("!=")
        key = clause[:idx].strip()
        value = _strip_quotes(clause[idx+2:].strip())
        return resolve_key(key, outcome, context) != value

    if "=" in clause:
        idx = clause.index("=")
        key = clause[:idx].strip()
        value = _strip_quotes(clause[idx+1:].strip())
        return resolve_key(key, outcome, context) == value

    # Bare key: truthy check
    resolved = resolve_key(clause, outcome, context)
    return bool(resolved) and resolved.lower() not in ("false", "0", "")


def evaluate_condition(
    condition: str,
    outcome: "Outcome",
    context: "Context",
) -> bool:
    """Evaluate a full condition expression (AND-joined clauses)."""
    if not condition or not condition.strip():
        return True

    clauses = condition.split("&&")
    for clause in clauses:
        clause = clause.strip()
        if not clause:
            continue
        if not evaluate_clause(clause, outcome, context):
            return False
    return True
