"""DOT file parser for the Attractor pipeline DSL.

Implements a strict subset of Graphviz DOT syntax as specified in the
Attractor specification Section 2.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Tuple

from .models import Edge, Graph, Node


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

class TT(Enum):
    """Token types."""
    DIGRAPH = auto()
    GRAPH_KW = auto()
    NODE_KW = auto()
    EDGE_KW = auto()
    SUBGRAPH = auto()
    STRICT = auto()
    IDENT = auto()
    STRING = auto()
    INT = auto()
    FLOAT = auto()
    BOOL = auto()
    DURATION = auto()
    ARROW = auto()          # ->
    LBRACE = auto()         # {
    RBRACE = auto()         # }
    LBRACKET = auto()       # [
    RBRACKET = auto()       # ]
    EQUALS = auto()         # =
    COMMA = auto()          # ,
    SEMICOLON = auto()      # ;
    EOF = auto()


@dataclass
class Token:
    type: TT
    value: Any
    pos: int = 0


KEYWORDS = {
    "digraph": TT.DIGRAPH,
    "graph": TT.GRAPH_KW,
    "node": TT.NODE_KW,
    "edge": TT.EDGE_KW,
    "subgraph": TT.SUBGRAPH,
    "strict": TT.STRICT,
    "true": TT.BOOL,
    "false": TT.BOOL,
}

DURATION_RE = re.compile(r"(\d+)(ms|s|m|h|d)")
FLOAT_RE = re.compile(r"-?\d*\.\d+")
INT_RE = re.compile(r"-?\d+")


def _strip_comments(src: str) -> str:
    """Remove // and /* */ comments from DOT source."""
    result = []
    i = 0
    while i < len(src):
        # Block comment
        if src[i:i+2] == "/*":
            end = src.find("*/", i + 2)
            if end == -1:
                break
            # Preserve newlines for line tracking
            newlines = src[i:end+2].count("\n")
            result.append("\n" * newlines)
            i = end + 2
        # Line comment
        elif src[i:i+2] == "//":
            end = src.find("\n", i)
            if end == -1:
                break
            result.append("\n")
            i = end + 1
        elif src[i:i+2] == "#" and (i == 0 or src[i-1] == "\n"):
            # Shell-style line comment
            end = src.find("\n", i)
            if end == -1:
                break
            result.append("\n")
            i = end + 1
        else:
            result.append(src[i])
            i += 1
    return "".join(result)


def _tokenize(src: str) -> List[Token]:
    """Convert source string to token list."""
    tokens: List[Token] = []
    i = 0
    n = len(src)

    while i < n:
        # Skip whitespace
        if src[i].isspace():
            i += 1
            continue

        pos = i

        # Arrow operator ->
        if src[i:i+2] == "->":
            tokens.append(Token(TT.ARROW, "->", pos))
            i += 2
            continue

        # Single-char tokens
        single = {"{": TT.LBRACE, "}": TT.RBRACE, "[": TT.LBRACKET,
                  "]": TT.RBRACKET, "=": TT.EQUALS, ",": TT.COMMA,
                  ";": TT.SEMICOLON}
        if src[i] in single:
            tokens.append(Token(single[src[i]], src[i], pos))
            i += 1
            continue

        # Quoted string
        if src[i] == '"':
            j = i + 1
            chars = []
            while j < n and src[j] != '"':
                if src[j] == '\\' and j + 1 < n:
                    esc = src[j+1]
                    if esc == '"':
                        chars.append('"')
                    elif esc == 'n':
                        chars.append('\n')
                    elif esc == 't':
                        chars.append('\t')
                    elif esc == '\\':
                        chars.append('\\')
                    else:
                        chars.append('\\')
                        chars.append(esc)
                    j += 2
                else:
                    chars.append(src[j])
                    j += 1
            if j < n:
                j += 1  # closing quote
            tokens.append(Token(TT.STRING, "".join(chars), pos))
            i = j
            continue

        # HTML-like labels <...> (treat as string)
        if src[i] == '<':
            depth = 0
            j = i
            while j < n:
                if src[j] == '<':
                    depth += 1
                elif src[j] == '>':
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            tokens.append(Token(TT.STRING, src[i:j], pos))
            i = j
            continue

        # Duration must come before float/int (e.g., 900s, 15m)
        m = DURATION_RE.match(src, i)
        if m:
            tokens.append(Token(TT.DURATION, m.group(0), pos))
            i = m.end()
            continue

        # Float
        m = FLOAT_RE.match(src, i)
        if m:
            tokens.append(Token(TT.FLOAT, float(m.group(0)), pos))
            i = m.end()
            continue

        # Integer (after float check)
        m = INT_RE.match(src, i)
        if m:
            tokens.append(Token(TT.INT, int(m.group(0)), pos))
            i = m.end()
            continue

        # Identifier or keyword
        if src[i].isalpha() or src[i] == '_':
            j = i
            while j < n and (src[j].isalnum() or src[j] in ('_', '.')):
                j += 1
            word = src[i:j]
            tt = KEYWORDS.get(word.lower())
            if tt == TT.BOOL:
                tokens.append(Token(TT.BOOL, word.lower() == "true", pos))
            elif tt:
                tokens.append(Token(tt, word, pos))
            else:
                tokens.append(Token(TT.IDENT, word, pos))
            i = j
            continue

        # Skip unknown characters
        i += 1

    tokens.append(Token(TT.EOF, None, n))
    return tokens


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

class ParseError(Exception):
    pass


class _Parser:
    def __init__(self, tokens: List[Token]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self) -> Token:
        return self._tokens[self._pos]

    def _advance(self) -> Token:
        tok = self._tokens[self._pos]
        if self._pos < len(self._tokens) - 1:
            self._pos += 1
        return tok

    def _expect(self, tt: TT) -> Token:
        tok = self._advance()
        if tok.type != tt:
            raise ParseError(
                f"Expected {tt.name} but got {tok.type.name} ({tok.value!r}) at pos {tok.pos}"
            )
        return tok

    def _match(self, *tts: TT) -> bool:
        return self._peek().type in tts

    def _consume_optional(self, tt: TT) -> bool:
        if self._match(tt):
            self._advance()
            return True
        return False

    # -----------------------------------------------------------------------

    def parse_graph(self) -> Graph:
        """Top-level: parse digraph statement."""
        self._consume_optional(TT.STRICT)

        if not self._match(TT.DIGRAPH):
            raise ParseError("Expected 'digraph' at top level")
        self._advance()

        # Graph name (optional)
        graph_id = "Pipeline"
        if self._match(TT.IDENT, TT.STRING):
            graph_id = str(self._advance().value)

        graph = Graph(id=graph_id)

        self._expect(TT.LBRACE)
        self._parse_stmt_list(graph, node_defaults={}, edge_defaults={})
        self._expect(TT.RBRACE)

        return graph

    def _parse_stmt_list(
        self,
        graph: Graph,
        node_defaults: Dict[str, Any],
        edge_defaults: Dict[str, Any],
    ) -> None:
        while not self._match(TT.RBRACE, TT.EOF):
            self._parse_stmt(graph, node_defaults, edge_defaults)
            self._consume_optional(TT.SEMICOLON)

    def _parse_stmt(
        self,
        graph: Graph,
        node_defaults: Dict[str, Any],
        edge_defaults: Dict[str, Any],
    ) -> None:
        tok = self._peek()

        # Graph attribute block: graph [...]
        if tok.type == TT.GRAPH_KW:
            self._advance()
            if self._match(TT.LBRACKET):
                attrs = self._parse_attr_block()
                graph.attrs.update(attrs)
            elif self._match(TT.EQUALS):
                # graph.key = value (not standard, skip)
                pass
            return

        # Node defaults: node [...]
        if tok.type == TT.NODE_KW:
            self._advance()
            if self._match(TT.LBRACKET):
                attrs = self._parse_attr_block()
                node_defaults.update(attrs)
            return

        # Edge defaults: edge [...]
        if tok.type == TT.EDGE_KW:
            self._advance()
            if self._match(TT.LBRACKET):
                attrs = self._parse_attr_block()
                edge_defaults.update(attrs)
            return

        # Subgraph
        if tok.type == TT.SUBGRAPH:
            self._parse_subgraph(graph, node_defaults, edge_defaults)
            return

        # Top-level key=value (e.g. rankdir=LR, goal="...")
        if tok.type in (TT.IDENT, TT.STRING) and self._pos + 1 < len(self._tokens):
            next_tok = self._tokens[self._pos + 1]
            if next_tok.type == TT.EQUALS:
                key = self._advance().value
                self._advance()  # consume =
                value = self._parse_value()
                graph.attrs[str(key)] = value
                return

        # Node or edge statement
        if tok.type in (TT.IDENT, TT.STRING):
            self._parse_node_or_edge(graph, node_defaults, edge_defaults)
            return

    def _parse_subgraph(
        self,
        graph: Graph,
        parent_node_defaults: Dict[str, Any],
        parent_edge_defaults: Dict[str, Any],
    ) -> None:
        self._advance()  # consume 'subgraph'

        sub_id = None
        if self._match(TT.IDENT, TT.STRING):
            sub_id = str(self._advance().value)

        self._expect(TT.LBRACE)

        # Subgraph gets its own node/edge defaults scoped within it
        sub_node_defaults = dict(parent_node_defaults)
        sub_edge_defaults = dict(parent_edge_defaults)

        # Derive class from subgraph label (will be merged later if label set)
        sub_label: Optional[str] = None

        # Peek for label attribute first
        # We'll process statements and collect nodes to assign subgraph class
        collected_nodes_before = set(graph.nodes.keys())

        # Handle label and node defaults inside subgraph
        while not self._match(TT.RBRACE, TT.EOF):
            t = self._peek()

            if t.type == TT.GRAPH_KW:
                self._advance()
                if self._match(TT.LBRACKET):
                    attrs = self._parse_attr_block()
                    # subgraph-level attrs: capture label
                    if "label" in attrs:
                        sub_label = attrs["label"]
                self._consume_optional(TT.SEMICOLON)
                continue

            if t.type == TT.NODE_KW:
                self._advance()
                if self._match(TT.LBRACKET):
                    attrs = self._parse_attr_block()
                    sub_node_defaults.update(attrs)
                self._consume_optional(TT.SEMICOLON)
                continue

            if t.type == TT.EDGE_KW:
                self._advance()
                if self._match(TT.LBRACKET):
                    attrs = self._parse_attr_block()
                    sub_edge_defaults.update(attrs)
                self._consume_optional(TT.SEMICOLON)
                continue

            # Check for label = "..." at subgraph level
            if t.type in (TT.IDENT, TT.STRING):
                next_tok = self._tokens[self._pos + 1] if self._pos + 1 < len(self._tokens) else None
                if next_tok and next_tok.type == TT.EQUALS:
                    key = self._advance().value
                    self._advance()  # =
                    value = self._parse_value()
                    if str(key) == "label":
                        sub_label = str(value)
                    self._consume_optional(TT.SEMICOLON)
                    continue

            self._parse_stmt(graph, sub_node_defaults, sub_edge_defaults)
            self._consume_optional(TT.SEMICOLON)

        self._expect(TT.RBRACE)

        # Derive class from subgraph label and apply to new nodes
        if sub_label:
            derived_class = _derive_class_from_label(sub_label)
            new_nodes = set(graph.nodes.keys()) - collected_nodes_before
            for nid in new_nodes:
                node = graph.nodes[nid]
                existing_class = node.attrs.get("class", "")
                if existing_class:
                    if derived_class not in existing_class.split(","):
                        node.attrs["class"] = existing_class + "," + derived_class
                else:
                    node.attrs.setdefault("class", derived_class)

    def _parse_node_or_edge(
        self,
        graph: Graph,
        node_defaults: Dict[str, Any],
        edge_defaults: Dict[str, Any],
    ) -> None:
        """Parse a node statement or an edge statement (potentially chained)."""
        first_id = str(self._advance().value)
        ids = [first_id]

        # Chained edges: A -> B -> C
        while self._match(TT.ARROW):
            self._advance()  # consume ->
            next_id = str(self._advance().value)
            ids.append(next_id)

        attrs: Dict[str, Any] = {}
        if self._match(TT.LBRACKET):
            attrs = self._parse_attr_block()

        if len(ids) == 1:
            # Node declaration
            node_id = ids[0]
            if node_id not in graph.nodes:
                merged = dict(node_defaults)
                merged.update(attrs)
                graph.nodes[node_id] = Node(id=node_id, attrs=merged)
            else:
                # Update existing node with new attrs (explicit override)
                merged = dict(node_defaults)
                merged.update(graph.nodes[node_id].attrs)
                merged.update(attrs)
                graph.nodes[node_id].attrs = merged
        else:
            # Edge declarations: ensure all nodes exist, then add edges
            for node_id in ids:
                if node_id not in graph.nodes:
                    graph.nodes[node_id] = Node(id=node_id, attrs=dict(node_defaults))

            # Create one edge per consecutive pair
            edge_attrs = dict(edge_defaults)
            edge_attrs.update(attrs)
            for i in range(len(ids) - 1):
                graph.edges.append(Edge(
                    from_node=ids[i],
                    to_node=ids[i + 1],
                    attrs=dict(edge_attrs),
                ))

    def _parse_attr_block(self) -> Dict[str, Any]:
        """Parse [...] attribute block."""
        self._expect(TT.LBRACKET)
        attrs: Dict[str, Any] = {}
        while not self._match(TT.RBRACKET, TT.EOF):
            key = self._parse_attr_key()
            self._expect(TT.EQUALS)
            value = self._parse_value()
            attrs[key] = value
            self._consume_optional(TT.COMMA)
            self._consume_optional(TT.SEMICOLON)
        self._expect(TT.RBRACKET)
        return attrs

    def _parse_attr_key(self) -> str:
        """Parse attribute key (possibly qualified: a.b.c)."""
        tok = self._advance()
        return str(tok.value)

    def _parse_value(self) -> Any:
        """Parse an attribute value."""
        tok = self._advance()
        if tok.type in (TT.STRING, TT.IDENT):
            return tok.value
        if tok.type == TT.INT:
            return tok.value
        if tok.type == TT.FLOAT:
            return tok.value
        if tok.type == TT.BOOL:
            return tok.value
        if tok.type == TT.DURATION:
            return tok.value
        return str(tok.value)


def _derive_class_from_label(label: str) -> str:
    """Derive CSS-like class name from a subgraph label."""
    result = label.lower()
    result = re.sub(r"[^a-z0-9-]", "-", result)
    result = re.sub(r"-+", "-", result)
    result = result.strip("-")
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_dot(source: str) -> Graph:
    """Parse a DOT source string into a Graph model.

    Raises ParseError if the input is invalid.
    """
    clean = _strip_comments(source)
    tokens = _tokenize(clean)
    parser = _Parser(tokens)
    graph = parser.parse_graph()
    return graph
