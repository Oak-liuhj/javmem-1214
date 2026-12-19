"""写账协作者之间共享的输入输出契约。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from javmem.application.extraction.verify import Checked


@dataclass(frozen=True, slots=True)
class WindowWriteRequest:
    """一个窗口写账请求。

    向量和包完成标记属于同一个 SQLite 事务的输入。协作者只读取这个对象和共享连接，不能自行提交事务，
    因而不会把一个窗口拆成多个可见的中间状态。
    """

    item: Checked
    vectors: Mapping[str, bytes]
    done: tuple[tuple[str, int], ...] = ()

    @classmethod
    def create(
        cls, item: Checked, vectors: Mapping[str, bytes], done: tuple[tuple[str, int], ...] | list[tuple[str, int]] = ()
    ) -> WindowWriteRequest:
        """从兼容的旧参数构造不可变写账请求。"""

        return cls(item=item, vectors=vectors, done=tuple(done))
