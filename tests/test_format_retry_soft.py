"""软变化判定在预算中断后沿用抽取链路的格式重试规则。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from test_format_retry import dear_bad, store  # noqa: F401  store 是 fixture
from test_soft_judge import pause_case

from javmem.application.extraction.extract import DONE, ExtractOptions
from javmem.application.extraction.soft.judge import SoftStore, run_judge
from javmem.infrastructure.models.claude import FakeSoftModel


def test_soft_changes_follow_the_same_rule(tmp_path: Path) -> None:
    options = ExtractOptions(tag="t", sleep=lambda _: None, concurrency=1)
    with SoftStore(tmp_path, exclusive=True) as store:
        run_judge([pause_case("Q01")], FakeSoftModel([dear_bad]), store, options=replace(options, budget=5_000_000))
        assert [row["status"] for row in store.calls()] == ["format_error"]
        assert run_judge([pause_case("Q01")], FakeSoftModel(), store, options=options).outcomes["Q01"].status == DONE
