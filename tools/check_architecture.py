"""检查 JavMem 的架构根目录和兼容入口，防止业务代码回到根包。"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "javmem"
ARCHITECTURE_PACKAGES = frozenset({"interfaces", "evaluation", "application", "infrastructure", "domain", "shared"})
COMPATIBILITY_PACKAGES = frozenset({"regress", "schedule"})
COMPATIBILITY_FILES = frozenset({"__init__.py", "__main__.py", "cli.py", "config.py", "packet.py", "sources.py"})


def _root_entries() -> list[str]:
    """返回根包中不属于架构层或兼容入口的条目。"""
    allowed = ARCHITECTURE_PACKAGES | COMPATIBILITY_PACKAGES
    return sorted(
        entry.name
        for entry in PACKAGE.iterdir()
        if entry.name != "__pycache__"
        and (
            (entry.is_dir() and entry.name not in allowed)
            or (entry.is_file() and entry.name not in COMPATIBILITY_FILES)
        )
    )


def _missing_layer_initializers() -> list[str]:
    """返回缺少包初始化文件的架构层。"""
    return sorted(name for name in ARCHITECTURE_PACKAGES if not (PACKAGE / name / "__init__.py").is_file())


def _compatibility_definitions() -> list[str]:
    """返回在根兼容模块中定义业务函数或类的文件。"""
    problems: list[str] = []
    for name in sorted(COMPATIBILITY_FILES - {"__init__.py"}):
        path = PACKAGE / name
        if not path.is_file():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if any(isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) for node in tree.body):
            problems.append(path.relative_to(ROOT).as_posix())
    return problems


def main() -> int:
    """检查根包只保留架构层和薄兼容入口。"""
    errors: list[str] = []
    for entry in _root_entries():
        errors.append(f"根包出现未分类条目：{entry}")
    for layer in _missing_layer_initializers():
        errors.append(f"架构层缺少 __init__.py：{layer}")
    for path in _compatibility_definitions():
        errors.append(f"兼容入口包含业务定义：{path}")
    if errors:
        print("\n".join(errors))
        return 1
    print("Architecture layout passed: six layers and thin compatibility entrypoints.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
