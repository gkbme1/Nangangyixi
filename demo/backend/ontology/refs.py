"""Extract what an ontology expression refers to, so that `uses` relations are
derived from the expressions themselves instead of being hand-written (§7.3)."""
from __future__ import annotations

import ast

NAV_BASES = {"h", "c", "furnace", "k", "self", "proposed"}
NAV_HOPS = {"hearths", "coils"}


def parse(expr: str) -> ast.Expression:
    return ast.parse(expr.strip(), mode="eval")


def _chain(node: ast.AST) -> list[str] | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return parts[::-1]
    return None


def references(expr: str) -> tuple[list[list[str]], set[str], set[str]]:
    """Return (attribute chains, bare names, called function names)."""
    tree = parse(expr)
    chains: list[list[str]] = []
    names: set[str] = set()
    calls: set[str] = set()
    inner: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls.add(node.func.id)
            inner.add(id(node.func))
        if isinstance(node, ast.Attribute):
            inner.add(id(node.value))
    for node in ast.walk(tree):
        if id(node) in inner:
            continue
        if isinstance(node, ast.Attribute):
            c = _chain(node)
            if c:
                chains.append(c)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return chains, names, calls
