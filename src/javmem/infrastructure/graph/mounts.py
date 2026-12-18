"""统一比较 Docker Desktop 和本机的挂载目录，避免误操作其他图库。"""

import re
from pathlib import Path

_DESKTOP = "/run/desktop/mnt/host/"
_DRIVE = re.compile(r"([a-zA-Z])(/.*)?$")  # /run/desktop/mnt/host/ 后面一个字母就是盘符（e/…）；wsl/… 这种不是


def host_dir(source: str) -> Path | None:
    """容器挂载的来源 → 本机的目录。Docker Desktop 写成 /run/desktop/mnt/host/q/… 的换成 Q:/…；
    /run/desktop/mnt/host/ 后面不是盘符的（WSL 的挂载）认不出，回 None。别的照原样。"""
    text = source.replace("\\", "/")
    if text.lower().startswith(_DESKTOP):
        found = _DRIVE.match(text[len(_DESKTOP) :])
        if found is None:
            return None
        return Path(found.group(1).upper() + ":" + (found.group(2) or "/"))
    return Path(text)


def same_dir(source: str, want: Path) -> bool:
    """无法识别的挂载来源一律视为不匹配。"""
    found = host_dir(source)
    if found is None:
        return False
    return str(found).replace("\\", "/").lower().rstrip("/") == str(want).replace("\\", "/").lower().rstrip("/")
