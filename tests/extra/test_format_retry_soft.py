"""格式错重试，软变化判定那一条：从 tests/test_format_retry.py 原样挪出来（D314 ③ 减肥块 3：问 Claude 的那一半在额外那一份里）。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from test_format_retry import dear_bad, store  # noqa: F401  store 是 fixture
from test_soft_judge import pause_case

from javmem.pipeline.extract import DONE, ExtractOptions
from javmem.soft.claude import FakeSoftModel
from javmem.soft.judge import SoftStore, run_judge


def test_soft_changes_follow_the_same_rule(tmp_path: Path) -> None:
    options = ExtractOptions(tag="t", sleep=lambda _: None, concurrency=1)
    with SoftStore(tmp_path, exclusive=True) as store:
        run_judge([pause_case("Q01")], FakeSoftModel([dear_bad]), store, options=replace(options, budget=5_000_000))
        assert [row["status"] for row in store.calls()] == ["format_error"]
        assert run_judge([pause_case("Q01")], FakeSoftModel(), store, options=options).outcomes["Q01"].status == DONE
