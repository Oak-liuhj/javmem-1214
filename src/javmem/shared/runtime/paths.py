"""输出路径约束。敏感的原话、问答日志和备份不能写进源码仓库。"""

from pathlib import Path


def inside_repo(path: Path) -> bool:
    """识别普通仓库和 Git 工作树，检查前先解析符号链接。"""
    resolved = path.resolve()
    return any(
        (folder / ".git").exists() and (folder / "src" / "javmem").is_dir() for folder in (resolved, *resolved.parents)
    )
