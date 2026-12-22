"""规9、规10（属性测试）：规9 调一次模型正好记一笔，同一个窗口不付两回，封顶最多冲过一次调用；规10 封顶、到点、限了个数截下来的不算
“试过了不行”，下回照常接着来，最后和一回顺顺当当抽完一样。

随机几包话（每包一个窗口），假模型随机闹毛病：有的窗口头一回回一份格式不对的，再问就好了（D305 ② 就是这样：头一回格式错，记了一笔，
还没来得及再试就碰上封顶，下一轮当成“试过了不行”再也不抽）。头一回抽随机截在：token 封顶（--budget）、只抽几个（--limit）、到点（
--max-minutes 0）；然后不截地再抽一回、再抽一回，写账。

- 规9：结果库里记的调用（calls）正好是假模型收到的回数；每个窗口成了的调用最多一笔；头一回截下来的那一遍，用掉的 token 最多比封顶
  多一回调用的量；
- 规10：抽完每个包都写完了（done），第三回一回都不调；写出来的账和模型从不闹毛病、一回抽完的一样。

钉的老毛病：A5（D305 ②）、`d81c1cb`（怪样子的回复让整批崩）。管的代码：pipeline/extract.py 的封顶、到点、格式错再试一回，pipeline/store.py
认“试过了不行”那一段。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import BOT, OWNER, Line, Packet, arrival, desk, flaky, talk, tier

STOPS = st.one_of(st.tuples(st.just("--budget"), st.integers(1_000, 20_000).map(str)),
                  st.tuples(st.just("--limit"), st.integers(1, 2).map(str)),
                  st.tuples(st.just("--max-minutes"), st.just("0")))


def calls(here) -> list[sqlite3.Row]:  # noqa: ANN001
    conn = sqlite3.connect(f"{(here.data / 'l3' / 'l3.db').resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT window_id, attempt, status, input_tokens + output_tokens AS tokens, run_id FROM calls"
                            " ORDER BY call_id").fetchall()
    finally:
        conn.close()


def baseline(template: Path, chosen: list[Packet]) -> dict:
    with desk(template) as clean:
        clean.deliver(chosen)
        clean.write()
        return clean.content(skip=("review_queue.quotes",))


FORMAT_THEN_CAPPED = ([Packet(2, (Line(45, OWNER, arrival("12-03")),)), Packet(3, (Line(45, BOT, arrival("12-09", BOT)),))],
                      0, 1.0, ("--budget", "6000"))


@tier(ci=12)
@given(case=st.tuples(talk(), st.integers(0, 10**6), st.sampled_from((0.0, 0.5, 1.0)), STOPS))
@example(case=FORMAT_THEN_CAPPED)
def test_stopping_early_is_not_failing_and_every_call_is_counted_once(template: Path, case: tuple) -> None:
    chosen, seed, chance, (option, value) = case
    with desk(template) as here:
        here.deliver(chosen)
        with flaky(seed, chance):
            first = here.run("extract", "--library", "prod", "--fake", "--tag", "t", option, value)
            first_calls = calls(here) if (here.data / "l3" / "l3.db").is_file() else []
            here.must("extract", "--library", "prod", "--fake", "--tag", "t")
            asked = len(here.questions)
            here.must("extract", "--library", "prod", "--fake", "--tag", "t")
        assert len(here.questions) == asked, f"都抽完了，第三回又调了 {len(here.questions) - asked} 回\n{here.transcript()}"
        recorded = calls(here)
        assert len(recorded) == len(here.questions), f"调了 {len(here.questions)} 回，记了 {len(recorded)} 笔\n{here.transcript()}"
        ok = [row["window_id"] for row in recorded if row["status"] == "ok"]
        assert len(ok) == len(set(ok)), f"同一个窗口成了两回（付了两回）：{ok}"
        if option == "--budget" and first_calls:
            biggest = max(row["tokens"] for row in first_calls)
            used = sum(row["tokens"] for row in first_calls)
            assert used <= int(value) + biggest, f"封顶 {value}，头一回用了 {used}（一回调用最多 {biggest}）"
        event(f"头一回截在 {option}，退出码 {first}；格式错 {sum(row['status'] != 'ok' for row in recorded)} 回")
        here.must("write", "--library", "prod", "--fake", "--fake-embeddings")
        left = [tuple(row) for row in here.rows("SELECT packet_id, extraction FROM packets WHERE extraction != 'done'")]
        assert not left, f"截下来的窗口没接着抽完、写完：{left}\n{here.transcript()}"
        assert here.content(skip=("review_queue.quotes",)) == baseline(template, chosen), "闹过毛病、截过以后写的账和一回抽完的不一样"
