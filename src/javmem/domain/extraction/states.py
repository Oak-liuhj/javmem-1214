"""记忆流水线使用的持久化状态和状态转换规则。

数据库把状态保存为字符串，业务代码通过这些枚举访问状态。这样状态值只有一个定义位置，
状态转换也可以在写入前被检查。枚举继承 ``str`` 是为了让已有的 JSON、日志和 SQL 参数继续使用
相同的字符串格式。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Final


class PacketState(str, Enum):
    """原文包在账本中的生命周期。"""

    REGISTERED = "registered"
    CURRENT = "current"
    SUPERSEDED = "superseded"


class ExtractionState(str, Enum):
    """原文包的抽取进度。"""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class MemoryState(str, Enum):
    """事实和关系的时间状态。"""

    ACTIVE = "active"
    PAUSED = "paused"
    ENDED = "ended"


class MemoryStatus(str, Enum):
    """事实和关系的可信状态。"""

    VERIFIED = "verified"
    INFERRED = "inferred"
    PENDING = "pending"


class ReviewItemKind(str, Enum):
    """待确认对象的类型。"""

    FACT = "fact"
    RELATION = "relation"


class FailureReason(str, Enum):
    """模型调用后需要统一识别的不可重试失败原因。"""

    LENGTH = "length"
    REFUSAL = "refusal"
    TOO_LONG = "too_long"
    CONTENT_REJECTED = "content_rejected"
    FORMAT_ERROR = "format_error"


class StateTransitionError(ValueError):
    """状态转换违反领域规则。"""


EXTRACTION_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    ExtractionState.QUEUED.value: frozenset(
        {ExtractionState.RUNNING.value, ExtractionState.DONE.value, ExtractionState.FAILED.value}
    ),
    ExtractionState.RUNNING.value: frozenset(
        {ExtractionState.QUEUED.value, ExtractionState.DONE.value, ExtractionState.FAILED.value}
    ),
    ExtractionState.DONE.value: frozenset({ExtractionState.QUEUED.value}),
    ExtractionState.FAILED.value: frozenset({ExtractionState.QUEUED.value, ExtractionState.RUNNING.value}),
    ExtractionState.SKIPPED.value: frozenset(),
}

MEMORY_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    MemoryState.ACTIVE.value: frozenset({MemoryState.PAUSED.value, MemoryState.ENDED.value}),
    MemoryState.PAUSED.value: frozenset({MemoryState.ACTIVE.value, MemoryState.ENDED.value}),
    MemoryState.ENDED.value: frozenset({MemoryState.ACTIVE.value}),
}


def ensure_extraction_transition(current: str, target: ExtractionState | str) -> None:
    """检查抽取状态转换，重复写入视为幂等操作。"""

    _ensure_transition(current, target, EXTRACTION_TRANSITIONS, "抽取状态")


def ensure_memory_transition(current: str, target: MemoryState | str) -> None:
    """检查事实或关系状态转换，重复写入视为幂等操作。"""

    _ensure_transition(current, target, MEMORY_TRANSITIONS, "记忆状态")


def _ensure_transition(
    current: str,
    target: str | Enum,
    transitions: Mapping[str, frozenset[str]],
    label: str,
) -> None:
    target_value = target.value if isinstance(target, Enum) else target
    if current == target_value:
        return
    if current not in transitions or target_value not in transitions:
        raise StateTransitionError(f"{label}不受支持：{current!r} -> {target_value!r}")
    if target_value not in transitions[current]:
        raise StateTransitionError(f"{label}不能从 {current!r} 转为 {target_value!r}")
