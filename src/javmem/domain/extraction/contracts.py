"""抽取结果的边界对象。

L3 结果会在结果库中以 JSON 保存。进入 L4 核验前先转换为这个对象，统一校验窗口编号和三个业务集合，
同时保留 ``Mapping`` 行为以兼容已有的提示词和测试代码。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast


@dataclass(frozen=True, slots=True)
class ExtractionPayload(Mapping[str, object]):
    """一个窗口的结构化抽取结果。

    ``entities``、``facts`` 和 ``relations`` 必须是数组。数组中的元素由 L3 核验层继续检查，
    这样格式错误的模型输出可以被记录为 ``bad_shape`` 并进入治理流程。窗口编号由窗口上下文校验，
    防止把别的窗口的结果误写进当前窗口。内部仍保留映射接口，降低对旧调用方的迁移成本。
    """

    _data: Mapping[str, object]

    @classmethod
    def from_mapping(cls, value: Mapping[str, object], *, expected_window_id: str | None = None) -> ExtractionPayload:
        """从 JSON 映射创建边界对象并校验三个集合。"""

        data = dict(value)
        window_id = data.get("window_id")
        if not isinstance(window_id, str) or not window_id:
            raise ValueError("抽取结果必须包含非空的 window_id")
        if expected_window_id is not None and window_id != expected_window_id:
            raise ValueError(f"抽取结果窗口编号不匹配：期望 {expected_window_id!r}，实际 {window_id!r}")
        for name in ("entities", "facts", "relations"):
            items = data.get(name, [])
            if not isinstance(items, list):
                raise ValueError(f"抽取结果的 {name} 必须是数组")
            data[name] = tuple(dict(item) if isinstance(item, Mapping) else item for item in items)
        return cls(MappingProxyType(data))

    @property
    def window_id(self) -> str:
        """结果所属的窗口编号。"""

        return str(self._data["window_id"])

    @property
    def entities(self) -> tuple[object, ...]:
        """抽取出的实体。"""

        return cast(tuple[object, ...], self._data["entities"])

    @property
    def facts(self) -> tuple[object, ...]:
        """抽取出的事实。"""

        return cast(tuple[object, ...], self._data["facts"])

    @property
    def relations(self) -> tuple[object, ...]:
        """抽取出的关系。"""

        return cast(tuple[object, ...], self._data["relations"])

    def as_dict(self) -> dict[str, object]:
        """返回可序列化且与旧 JSON 结构一致的字典。"""

        result = dict(self._data)
        for name in ("entities", "facts", "relations"):
            result[name] = [
                dict(item) if isinstance(item, Mapping) else item for item in cast(tuple[object, ...], self._data[name])
            ]
        return result

    def __getitem__(self, key: str) -> object:
        value = self._data[key]
        if key in {"entities", "facts", "relations"}:
            return [dict(item) if isinstance(item, Mapping) else item for item in cast(tuple[object, ...], value)]
        return value

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)
