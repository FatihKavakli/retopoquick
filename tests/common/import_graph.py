"""Static import graph of the add-on (module-level imports only), for architecture tests.

Only imports executed at module import time are considered: imports inside functions or
methods are deferred and cannot create import-time cycles, so they are ignored.
`if`/`try` blocks at module level are included (they run at import time).
"""

import ast
from pathlib import Path

from tests.common import ADDON_DIR

EXCLUDED_TOP = set()


def module_name(path: Path) -> str:
    parts = list(path.relative_to(ADDON_DIR).with_suffix('').parts)
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def addon_modules():
    mods = {}
    for p in sorted(ADDON_DIR.rglob('*.py')):
        rel = p.relative_to(ADDON_DIR)
        if '__pycache__' in rel.parts or rel.parts[0] in EXCLUDED_TOP:
            continue
        mods[module_name(p)] = p
    return mods


def _module_level_imports(tree):
    """Yield Import/ImportFrom nodes that run at import time (not inside def/class bodies' functions)."""
    stack = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        elif isinstance(node, ast.ClassDef):
            stack.extend(n for n in node.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        else:
            for field in ('body', 'orelse', 'finalbody', 'handlers'):
                stack.extend(getattr(node, field, []) or [])


def _resolve(current: str, is_pkg: bool, node: ast.ImportFrom, mods):
    pkg_parts = current.split('.') if current else []
    if not is_pkg:
        pkg_parts = pkg_parts[:-1]
    base = pkg_parts[:len(pkg_parts) - (node.level - 1)] if node.level > 1 else pkg_parts
    prefix = '.'.join(base + (node.module.split('.') if node.module else []))
    subs = []
    for alias in node.names:                      # `from .pkg import submodule`
        cand = f'{prefix}.{alias.name}' if prefix else alias.name
        if cand in mods:
            subs.append(cand)
    # `from . import a, b` with only submodules needs the package initialized, which it already is
    # (a module's package is imported before it): not a dependency on the package's own code
    if prefix in mods and len(subs) < len(node.names):
        subs.append(prefix)
    return subs


def build_graph():
    mods = addon_modules()
    graph = {m: set() for m in mods}
    for name, path in mods.items():
        tree = ast.parse(path.read_text(encoding='utf-8'))
        is_pkg = path.name == '__init__.py'
        for node in _module_level_imports(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                for t in _resolve(name, is_pkg, node, mods):
                    if t != name:
                        graph[name].add(t)
    return graph


def strongly_connected_components(graph):
    """Tarjan's algorithm; returns SCCs with more than one module (import cycles)."""
    index, low, on_stack, stack, out = {}, {}, set(), [], []
    counter = [0]

    def visit(v):
        index[v] = low[v] = counter[0]; counter[0] += 1
        stack.append(v); on_stack.add(v)
        for w in graph.get(v, ()):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop(); on_stack.discard(w); comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    import sys
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 10000))
    try:
        for v in sorted(graph):
            if v not in index:
                visit(v)
    finally:
        sys.setrecursionlimit(old)
    return sorted(out)


def reachable(graph, start):
    seen, todo = set(), [start]
    while todo:
        v = todo.pop()
        for w in graph.get(v, ()):
            if w not in seen:
                seen.add(w); todo.append(w)
    return seen
