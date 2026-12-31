"""Backend module-boundary and import-cycle invariants (C1)."""

import ast
from collections import defaultdict
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("app", "rag", "db", "guardrails", "tools", "ingestion")


def _backend_modules() -> dict[str, Path]:
    modules: dict[str, Path] = {}
    for pkg in PACKAGES:
        pkg_dir = BACKEND_ROOT / pkg
        if not pkg_dir.is_dir():
            continue
        for path in pkg_dir.rglob("*.py"):
            if "migrations" in path.parts or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(BACKEND_ROOT).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if parts:
                modules[".".join(parts)] = path
    return modules


def _imported_internal_modules(path: Path, known: set[str], self_mod: str) -> set[str]:
    """Walk every import statement in `path` (top-level and function-local) and resolve to
    known backend module names."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                for cand in (name, ".".join(name.split(".")[:2])):
                    if cand in known and cand != self_mod:
                        found.add(cand)
        elif isinstance(node, ast.ImportFrom) and node.module:
            base = node.module
            for cand in (base, ".".join(base.split(".")[:2])):
                if cand in known and cand != self_mod:
                    found.add(cand)
            for alias in node.names:
                full = f"{base}.{alias.name}"
                if full in known and full != self_mod:
                    found.add(full)
    return found


def _strongly_connected_cycles(edges: dict[str, set[str]], nodes: set[str]) -> list[list[str]]:
    """Tarjan SCC: return every strongly connected component with >1 module."""
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            scc: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1:
                cycles.append(sorted(scc))

    for mod in sorted(nodes):
        if mod not in indices:
            strongconnect(mod)
    return cycles


def test_backend_has_zero_circular_imports() -> None:
    """No strongly connected import cycles may exist across backend packages, even hidden
    inside function-local imports."""
    modules = _backend_modules()
    known = set(modules)
    edges: dict[str, set[str]] = defaultdict(set)
    for mod, path in modules.items():
        edges[mod] = _imported_internal_modules(path, known, mod)
    cycles = _strongly_connected_cycles(edges, known)
    assert cycles == [], f"circular import SCCs detected: {cycles}"


def test_rag_never_imports_app_except_config() -> None:
    """Dependency direction is strictly `app -> rag`; `rag/*` may only read `app.config`."""
    modules = _backend_modules()
    known = set(modules)
    violations: list[tuple[str, str]] = []
    for mod, path in sorted(modules.items()):
        if mod != "rag" and not mod.startswith("rag."):
            continue
        for target in sorted(_imported_internal_modules(path, known, mod)):
            if (target == "app" or target.startswith("app.")) and target != "app.config":
                violations.append((mod, target))
    assert violations == [], f"disallowed rag -> app imports: {violations}"


def test_sibling_app_modules_never_import_app_ask() -> None:
    """Shared runtime helpers live in `app.runtime`, never imported from `app.ask`."""
    modules = _backend_modules()
    known = set(modules)
    isolated = (
        "app.feedback",
        "app.locations",
        "app.eligibility",
        "app.usage",
        "app.changelog",
        "app.retention",
    )
    violations: list[str] = []
    for mod in isolated:
        assert mod in modules, f"expected module {mod} to exist"
        if "app.ask" in _imported_internal_modules(modules[mod], known, mod):
            violations.append(mod)
    assert violations == [], f"app modules still importing app.ask: {violations}"


def test_runtime_reexports_preserve_dependency_override_identity() -> None:
    """FastAPI `dependency_overrides` keys by function object identity: re-exports in
    `app.ask` and `app.locations` must reference the exact `app.runtime` objects."""
    from app import ask, locations, runtime

    assert ask.api_engine is runtime.api_engine
    assert ask.get_guard is runtime.get_guard
    assert ask.get_quota_reader is runtime.get_quota_reader
    assert ask.get_breaker is runtime.get_breaker
    assert ask.get_query_logger is runtime.get_query_logger
    assert ask.CircuitBreaker is runtime.CircuitBreaker
    assert ask.client_ip is runtime.client_ip
    assert ask.default_answerer is runtime.default_answerer
    assert locations.get_location_searcher is runtime.get_location_searcher
