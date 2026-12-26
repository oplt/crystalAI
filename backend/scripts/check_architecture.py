"""Reject persistence and repository access from module HTTP route adapters."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
ROUTE_PATTERNS = {"router.py", "_router.py", "routes.py", "_routes.py"}
FORBIDDEN_IMPORT_PARTS = (".repository",)
FORBIDDEN_SQL_NAMES = {"select", "insert", "update", "delete", "text"}
FORBIDDEN_SESSION_METHODS = {
    "add",
    "add_all",
    "commit",
    "delete",
    "execute",
    "flush",
    "rollback",
    "scalar",
    "scalars",
}


def route_files() -> list[Path]:
    """Return the module route adapters covered by this boundary check."""
    return sorted(
        path
        for path in (BACKEND / "modules").rglob("*.py")
        if path.name in ROUTE_PATTERNS or path.name.endswith(("_routes.py", "_router.py"))
    )


def check_file(path: Path) -> list[str]:
    """Return route-adapter violations found in one Python source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations: list[str] = []
    display_path = path.relative_to(ROOT)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if any(part in module for part in FORBIDDEN_IMPORT_PARTS):
                violations.append(f"{display_path}:{node.lineno}: imports {module}")
            if module == "sqlalchemy" and any(
                alias.name in FORBIDDEN_SQL_NAMES for alias in node.names
            ):
                violations.append(f"{display_path}:{node.lineno}: imports SQL expression")
        elif isinstance(node, ast.Import):
            violations.extend(
                f"{display_path}:{node.lineno}: imports {alias.name}"
                for alias in node.names
                if any(part in alias.name for part in FORBIDDEN_IMPORT_PARTS)
            )
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in {"db", "session"}
            and node.func.attr in FORBIDDEN_SESSION_METHODS
        ):
            violations.append(f"{display_path}:{node.lineno}: direct session operation")
    return violations


def main() -> int:
    files = route_files()
    if not files:
        sys.stderr.write("No module route adapters found; architecture check is not meaningful.\n")
        return 1
    violations = [violation for path in files for violation in check_file(path)]
    if violations:
        sys.stderr.write("Route boundary violations detected:\n")
        sys.stderr.write("\n".join(violations) + "\n")
        return 1
    sys.stdout.write(f"Route boundary check passed ({len(files)} route adapters)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
