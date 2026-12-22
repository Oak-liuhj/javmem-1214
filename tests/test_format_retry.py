"""格式错的那次重试被封顶、到点截掉的，不算“错过了”，下回接着抽（D305 ②，H3.23 A5）。

格式错要重试一次，头一次错的当场就记了账；再试以前碰上封顶、到点、整批停，就没有第二次。以前只看最后一次是格式错就当重调也没用：
以后不再抽，写账把包标成 failed，要人加 --retry-failed。现在连着错了两次才算，L3、模型复核、判断 C、软变化用同一份规矩
（pipeline.store.final_failure）。样例都是编的，只用假模型。
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from hypothesis import example, given
from hypothesis import strategies as st
from test_extract import OPTIONS, PATTERNS, chat_packet, windows_of
from test_queue_failed import PACKET, WRITE, extract_then, failed_items, state

from javmem.application.extraction.extract import DONE, FAILED, ExtractOptions, run_extraction
from javmem.infrastructure.models.llm import FakeModel, ModelReply, Usage
from javmem.infrastructure.storage.store import FORMAT_ATTEMPTS, PERMANENT_FAILURES, ResultStore, final_failure
from javmem.interfaces.commands.cli import main


@pytest.fixture
def store(tmp_path: Path) -> ResultStore:
    with ResultStore(tmp_path / "l3") as opened:
        yield opened


def late_bad(deadline: float):  # noqa: ANN201
    def reply(system: str, user: str) -> ModelReply:
        while time.monotonic() <= deadline:  # 回来时已经过了截止时间
            time.sleep(0.01)
        return ModelReply("{不是 JSON", "stop", Usage(10, 10), "fake-model", 0.0)

    return reply


def dear_bad(system: str, user: str) -> ModelReply:
    return ModelReply("{不是 JSON", "stop", Usage(5_000_000, 10), "fake-model", 0.0)  # 一次就把封顶用完


def cuts() -> list[tuple[object, ExtractOptions]]:
    """截掉那次重试的两种：到点、封顶。"""
    deadline = time.monotonic() + 1.5  # 机器忙的时候也来得及开始头一次
    return [(late_bad(deadline), replace(OPTIONS, deadline=deadline)), (dear_bad, replace(OPTIONS, budget=5_000_000))]


@pytest.mark.parametrize("kind", [0, 1], ids=["到点", "封顶"])
def test_a_retry_that_was_cut_off_is_tried_again_next_time(store: ResultStore, kind: int) -> None:
    windows = windows_of(chat_packet("2026-11-08_2330", "一件事 1。"))
    bad, options = cuts()[kind]
    first = run_extraction(windows, FakeModel([bad]), store, patterns=PATTERNS, options=options)
    assert [outcome.attempts for outcome in first.outcomes] == [1] and first.outcomes[0].status == FAILED
    key = first.outcomes[0].cache_key
    assert store.last_failure(key) is None
    again = FakeModel()
    assert [outcome.status for outcome in run_extraction(windows, again, store, patterns=PATTERNS, options=OPTIONS).outcomes] == [DONE]
    assert len(again.calls) == 1


def test_two_bad_replies_across_two_runs_are_final(store: ResultStore) -> None:
    """截掉以后下一回头一次又错：连着两次了，不再往下试，不加 --retry-failed 也不再调。"""
    windows = windows_of(chat_packet("2026-11-08_2330", "一件事 1。"))
    for _ in range(2):
        run_extraction(windows, FakeModel([dear_bad]), store, patterns=PATTERNS, options=replace(OPTIONS, budget=5_000_000))
    model = FakeModel()
    (outcome,) = run_extraction(windows, model, store, patterns=PATTERNS, options=OPTIONS).outcomes
    assert (outcome.status, outcome.detail, model.calls) == (FAILED, "failed_before: format_error", [])


def test_the_packet_stays_queued_and_the_next_run_extracts_it(world: World) -> None:
    """写账看到的也一样：只错了一次的不标 failed，留着排队；下一次照常抽，不用 --retry-failed。"""
    extract_then(world, "format_error", times=1)
    assert main(WRITE) == 1
    assert state(world) == ("queued", None) and failed_items(world) == []
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(WRITE) == 0 and world.packet_row(PACKET)["extraction"] == "done"  # type: ignore[index]


statuses = st.lists(st.sampled_from(sorted(PERMANENT_FAILURES) + ["ok", "rate_limit", "transport", "server_error"]).flatmap(
    lambda one: st.sampled_from((one, f"{one}_estimated"))), max_size=5)


@given(newest_first=statuses)
@example(newest_first=["format_error"])
@example(newest_first=["format_error", "transport_estimated", "format_error"])
def test_only_a_retry_that_really_failed_is_final(newest_first: list[str]) -> None:
    found = final_failure(newest_first)
    plain = [one.removesuffix("_estimated") for one in newest_first]
    if not plain or plain[0] not in PERMANENT_FAILURES:
        assert found is None
    elif plain[0] == "format_error":
        assert (found == "format_error") == (plain[:FORMAT_ATTEMPTS].count("format_error") == FORMAT_ATTEMPTS)
    else:
        assert found == plain[0]  # 别的一次就算
