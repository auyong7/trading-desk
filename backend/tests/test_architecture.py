"""Dependency-direction tests (audit 2026-09-25 low finding): catches a
layering violation the way the one this audit already found and fixed
looked — app/tasks/backtest_tasks.py importing RunRequest and a private
_execute_run straight from app/api/backtest.py, the HTTP adapter module
(fixed by extracting backtest/service.py) — before it ships, rather than
during the next audit.

Layers, each allowed to import only from itself and the ones below it:
  app.api    (HTTP delivery)
  app.tasks  (Celery delivery)
  domain     (analysis, backtest, execution, ingest, risk, ai — business logic)
  app.core / app.models  (infrastructure and data — the foundation)

Static AST scan, not import-time introspection: catches the lazy,
function-body imports this codebase uses throughout to dodge circular
imports (e.g. app/api/backtest.py's `from app.tasks.backtest_tasks import
run_backtest_job` inside submit_job) just as well as top-of-file ones —
those represent a real dependency direction even though they're deferred.
"""
import ast
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parent.parent

DOMAIN_PACKAGES = {"analysis", "backtest", "execution", "ingest", "risk", "ai"}
FOUNDATION_PACKAGES = {"app.core", "app.models"}

# execution/executor.py imports app.tasks.execution_tasks.sync_single_order
# only to call .apply_async() on it — dispatching a fire-and-forget Celery
# follow-up job, not reusing task-layer business logic in-process. That's
# the same sanctioned pattern app/api/backtest.py's submit_job uses
# (api -> tasks is an allowed direction here); the audit's actual complaint
# — and what backtest/service.py and journal/repository.py were extracted
# to fix — was a worker importing and directly *calling* a private function
# owned by another layer to run its logic synchronously, not dispatching a
# named task by reference. Narrow, explicit exemption rather than a rule
# that would force restructuring live order-execution dispatch as a side
# effect of adding this test.
_EXECUTOR_TASK_DISPATCH_EXEMPTION = "execution/executor.py"


def _iter_py_files(package_dir: Path):
    for path in package_dir.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        yield path


def _imported_top_level_modules(path: Path) -> set[str]:
    """Every module a file imports from, anywhere in it (module level or
    nested in a function/class body) — dotted paths collapsed to their
    first two segments (e.g. "app.tasks.backtest_tasks" -> "app.tasks",
    "analysis.scanner" -> "analysis")."""
    tree = ast.parse(path.read_text(), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.level == 0:  # skip relative imports
                modules.add(node.module)
    collapsed = set()
    for m in modules:
        parts = m.split(".")
        collapsed.add(".".join(parts[:2]) if parts[0] == "app" else parts[0])
    return collapsed


def _forbidden_imports(package_dir: Path, forbidden: set[str]) -> list[str]:
    violations = []
    for path in _iter_py_files(package_dir):
        rel = str(path.relative_to(BACKEND_ROOT))
        if rel == _EXECUTOR_TASK_DISPATCH_EXEMPTION and forbidden == {"app.api", "app.tasks"}:
            continue
        hit = _imported_top_level_modules(path) & forbidden
        if hit:
            violations.append(f"{rel} imports {sorted(hit)}")
    return violations


def test_tasks_do_not_import_the_api_layer():
    """Celery workers must call a delivery-neutral domain service, never
    the HTTP adapter layer directly — the exact issue backtest/service.py
    was extracted to fix."""
    violations = _forbidden_imports(BACKEND_ROOT / "app" / "tasks", {"app.api"})
    assert not violations, "app/tasks importing app/api:\n" + "\n".join(violations)


@pytest.mark.parametrize("package", sorted(DOMAIN_PACKAGES))
def test_domain_packages_do_not_import_delivery_layers(package):
    """Business logic (analysis/backtest/execution/ingest/risk/ai) must not
    depend on how it's triggered — neither HTTP routes nor Celery tasks."""
    violations = _forbidden_imports(BACKEND_ROOT / package, {"app.api", "app.tasks"})
    assert not violations, f"{package} importing a delivery layer:\n" + "\n".join(violations)


def test_core_does_not_import_upward():
    """app/core is the infrastructure foundation (DB, config, auth
    primitives, redis) — it must not depend on delivery layers or domain
    packages built on top of it."""
    violations = _forbidden_imports(
        BACKEND_ROOT / "app" / "core", {"app.api", "app.tasks", *DOMAIN_PACKAGES})
    assert not violations, "app/core importing upward:\n" + "\n".join(violations)


def test_models_do_not_import_upward():
    """app/models (ORM) is the lowest layer — every import here becomes a
    dependency of literally everything else in the app."""
    violations = _forbidden_imports(
        BACKEND_ROOT / "app" / "models", {"app.api", "app.tasks", *DOMAIN_PACKAGES})
    assert not violations, "app/models importing upward:\n" + "\n".join(violations)
