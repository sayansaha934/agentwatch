"""The hook starts a new Python process on every agent tool call.

To keep it fast, `agentwatch`, `agentwatch.core` and `agentwatch.hook` may import
only the standard library and each other. These tests enforce that rule.
"""

import ast
import subprocess
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "agentwatch"
HOT_PATH_PACKAGES = ("agentwatch", "agentwatch.core", "agentwatch.adapters", "agentwatch.hook")


def _module_name(path: Path) -> str:
    parts = path.relative_to(PACKAGE_ROOT.parent).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _hot_path_files() -> list[Path]:
    files = [PACKAGE_ROOT / "__init__.py"]
    for sub in ("core", "adapters", "hook"):
        files.extend(sorted((PACKAGE_ROOT / sub).rglob("*.py")))
    return files


def _is_allowed(imported: str) -> bool:
    top = imported.split(".")[0]
    if top in sys.stdlib_module_names:
        return True
    if imported == "agentwatch":
        return True
    return any(imported == p or imported.startswith(p + ".") for p in HOT_PATH_PACKAGES[1:])


def _imports(path: Path) -> list[str]:
    module = _module_name(path)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    return _imports_in_source(path.read_text(), package)


def _imports_in_source(source: str, package: str) -> list[str]:
    """Absolute names imported by `source`, a module inside `package`."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                base = node.module or ""
            else:
                anchor = package.split(".")
                anchor = anchor[: len(anchor) - (node.level - 1)]
                base = ".".join([*anchor, node.module] if node.module else anchor)
            # `from agentwatch import core` imports a submodule, so check each name.
            found.extend(f"{base}.{alias.name}" if base == "agentwatch" else base for alias in node.names)
    return found


def test_hot_path_source_imports_only_stdlib() -> None:
    violations = [
        f"{path.relative_to(PACKAGE_ROOT.parent)}: imports {name}"
        for path in _hot_path_files()
        for name in _imports(path)
        if not _is_allowed(name)
    ]
    assert not violations, "Hot-path modules must import only the standard library:\n" + "\n".join(violations)


def test_hot_path_runtime_loads_no_third_party_modules() -> None:
    # Count only modules that importing the hook path adds. The interpreter may load
    # others (such as sitecustomize) at startup, before any AgentWatch code runs.
    code = (
        "import sys\n"
        "before = set(sys.modules)\n"
        "import agentwatch.core, agentwatch.hook.main, agentwatch.adapters.claude_code\n"
        "names = {m.split('.')[0] for m in set(sys.modules) - before}\n"
        "print('\\n'.join(sorted(n for n in names "
        "if n not in sys.stdlib_module_names and n != 'agentwatch' and not n.startswith('_'))))\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = result.stdout.split()
    assert loaded == [], f"Importing the hook path loaded third-party modules: {loaded}"


def test_import_checker_flags_third_party_and_cli_imports() -> None:
    source = (
        "import json\n"
        "import yaml\n"
        "from pydantic import BaseModel\n"
        "from ..cli import app\n"
        "from ..core import policy\n"
        "from agentwatch import server\n"
    )
    names = _imports_in_source(source, "agentwatch.hook")
    flagged = [name for name in names if not _is_allowed(name)]
    assert flagged == ["yaml", "pydantic", "agentwatch.cli", "agentwatch.server"]


def test_is_allowed_permits_only_hot_path_packages() -> None:
    assert _is_allowed("agentwatch.core.policy")
    assert _is_allowed("agentwatch.hook")
    assert not _is_allowed("agentwatch.daemon")
