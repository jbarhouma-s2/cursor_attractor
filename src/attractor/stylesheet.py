"""Model stylesheet parser and applier for Attractor.

CSS-like stylesheet that maps selectors to LLM configuration properties.

Grammar:
    Stylesheet    ::= Rule+
    Rule          ::= Selector '{' Declaration ( ';' Declaration )* ';'? '}'
    Selector      ::= '*' | '#' Identifier | '.' ClassName
    Declaration   ::= Property ':' PropertyValue
    Property      ::= 'llm_model' | 'llm_provider' | 'reasoning_effort'
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Graph, Node


VALID_PROPERTIES = {"llm_model", "llm_provider", "reasoning_effort"}


@dataclass
class Declaration:
    property: str
    value: str


@dataclass
class Rule:
    selector: str           # raw selector string
    selector_type: str      # "universal", "class", "id"
    selector_value: str     # class name or node id (empty for universal)
    specificity: int        # 0=universal, 1=class, 2=id
    declarations: List[Declaration] = field(default_factory=list)


class StylesheetParseError(Exception):
    pass


def _parse_stylesheet(css: str) -> List[Rule]:
    """Parse a CSS-like stylesheet string into a list of Rule objects."""
    if not css or not css.strip():
        return []

    rules: List[Rule] = []

    # Tokenize into selector + block pairs
    css = css.strip()
    i = 0
    n = len(css)

    while i < n:
        # Skip whitespace
        while i < n and css[i].isspace():
            i += 1
        if i >= n:
            break

        # Read selector (everything up to '{')
        selector_start = i
        while i < n and css[i] != '{':
            i += 1
        if i >= n:
            break
        selector_raw = css[selector_start:i].strip()
        i += 1  # consume '{'

        # Read block (everything up to '}')
        block_start = i
        depth = 1
        while i < n and depth > 0:
            if css[i] == '{':
                depth += 1
            elif css[i] == '}':
                depth -= 1
            i += 1
        block = css[block_start:i-1]

        if not selector_raw:
            continue

        # Determine selector type and specificity
        if selector_raw == "*":
            sel_type, sel_value, spec = "universal", "", 0
        elif selector_raw.startswith("#"):
            sel_type, sel_value, spec = "id", selector_raw[1:].strip(), 2
        elif selector_raw.startswith("."):
            sel_type, sel_value, spec = "class", selector_raw[1:].strip(), 1
        else:
            # Treat bare identifier as universal-ish (shape name)
            sel_type, sel_value, spec = "shape", selector_raw.strip(), 0

        # Parse declarations
        declarations: List[Declaration] = []
        for decl_str in block.split(";"):
            decl_str = decl_str.strip()
            if not decl_str:
                continue
            if ":" not in decl_str:
                continue
            prop, _, val = decl_str.partition(":")
            prop = prop.strip()
            val = val.strip().strip('"').strip("'")
            if prop in VALID_PROPERTIES:
                declarations.append(Declaration(property=prop, value=val))

        if declarations:
            rules.append(Rule(
                selector=selector_raw,
                selector_type=sel_type,
                selector_value=sel_value,
                specificity=spec,
                declarations=declarations,
            ))

    return rules


def apply_stylesheet(graph: "Graph") -> None:
    """Apply the model_stylesheet attribute to all nodes in the graph.

    Only sets properties that the node does not already have explicitly.
    Specificity order: universal (0) < class (1) < id (2).
    Later rules of equal specificity override earlier ones.
    """
    css = graph.model_stylesheet
    if not css:
        return

    rules = _parse_stylesheet(css)
    if not rules:
        return

    for node in graph.nodes.values():
        # Build resolved properties: start with lowest specificity, override up
        resolved: Dict[str, tuple] = {}  # prop -> (value, specificity)

        for rule in rules:
            if _matches(rule, node):
                for decl in rule.declarations:
                    existing = resolved.get(decl.property)
                    if existing is None or rule.specificity >= existing[1]:
                        resolved[decl.property] = (decl.value, rule.specificity)

        # Apply resolved properties only where node doesn't have explicit values
        for prop, (value, _) in resolved.items():
            if prop not in node.attrs:
                node.attrs[prop] = value


def _matches(rule: Rule, node: "Node") -> bool:
    """Check if a rule selector matches a node."""
    if rule.selector_type == "universal":
        return True

    if rule.selector_type == "id":
        return node.id == rule.selector_value

    if rule.selector_type == "class":
        return rule.selector_value in node.classes

    if rule.selector_type == "shape":
        return node.shape == rule.selector_value

    return False
