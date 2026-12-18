"""备份与巡检报告共用的磁盘容量显示。"""

KIBIBYTE = 1024


def format_size(size: float) -> str:
    """沿用原有报告的二进制换算与单位标签。"""
    for unit in ("B", "KB", "MB", "GB"):
        if size < KIBIBYTE:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= KIBIBYTE
    return f"{size:.1f} TB"
