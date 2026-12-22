"""格式错重试，模型复核那一条：从 tests/test_format_retry.py 原样挪出来（D314 ③ 减肥块 3：复核调模型的那一半在额外那一份里）。"""

from __future__ import annotations

from dataclasses import replace

from test_extract import OPTIONS, PATTERNS
from test_format_retry import dear_bad, store  # noqa: F401  store 是 fixture
from test_recheck import LINES
from test_recheck_run import GOOD, answer, checked, window_of

from javmem.application.extraction.extract import DONE
from javmem.application.extraction.recheck_run import run_recheck
from javmem.infrastructure.models.llm import FakeModel
from javmem.infrastructure.storage.store import ResultStore


def test_the_recheck_follows_the_same_rule(store: ResultStore) -> None:
    item = checked(window_of(*LINES), GOOD)
    run_recheck([item], FakeModel([dear_bad]), store, patterns=PATTERNS, options=replace(OPTIONS, budget=5_000_000))
    assert [row["status"] for row in store.recheck_calls()] == ["format_error"]
    model = FakeModel([answer(("F1", "supported", ""), ("F2", "supported", ""))])
    assert run_recheck([item], model, store, patterns=PATTERNS, options=OPTIONS).outcomes[0].status == DONE
