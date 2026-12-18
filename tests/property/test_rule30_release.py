"""规30（属性测试）：换版本全成或全退；整本重建换上前后，人定的事、看过了的、撤回都在；旧代码打不开新账本时说清楚；
重建断了再跑接着建。

照“换版本”的做法走：`javmem backup` 拍快照，`javmem rebuild` 在旁边建一套新的（假模型、假向量），`javmem release swap`
对调进来。数据目录、快照、新的一套、放换下来的地方都在这个例子的临时目录里。

- a：对调以前随机出一样事：拍快照以后又收了一个包（账本变了），或者另一个进程开着账本这一摊里的一个文件（挪不动），或者什么都
  没出。对照：退出码只有 0、1、5；1、5 的数据目录一个文件都没变（锁文件、SQLite 的 -wal、-shm 不算），放换下来的地方是空的，
  没有“挪到一半”的记录；0 的账本这一摊（账本、结果库、向量、归档）一个文件一个文件就是新建的那一套，换下来的就是原来的，
  收件目录、logs/ 没动。
- b：主人随机做几件事：冻结一条、定一条待确认、撤回一个包、把巡检报的 daily 缺口标“看过了”，然后拍快照、重建、对调。对照：
  换上以后冻结的那几条、定过的待确认（编号、定成什么）、撤回的包都和换以前一样；巡检报的 daily 缺口（标过“看过了”的不报）：没看过的
  可以连成一段（撤回了中间一个 daily 包：旧账本里它算收到过，重建不收它），可不能悄悄没了、不能凭空多出来；只有重建报告里列了
  “换上以后不报了”的那几段可以不再报（撤回了头一个、最后一个 daily 包），列了的就要有一回“要看”（重建退出码 1）。

- c：账本比代码新几版（换回旧代码、账本没换回来的样子）：随机一条会开账本的命令，一定不做、说“账本的版本比代码新”，账本一个字节
  不变。有几条说反了、没说清楚：毛病 11，钉成预期失败。
- d：重建在随机一步断了（SQLite 那一句被打断），再跑一遍：接着建完，和一回建完的一样；接着建时换了 --caches 报 2，建好的不动。

钉的老毛病：`d487bf3`（多样一次挪出、挪不回去没记；拍快照以后变了没退回）、`81cb7a6`（换下来的账本被改）、`c805f13`（重建不带
“看过了”，旧缺口又冒出来）、`33c6674`（看过了的搬运）。管的代码：release.py、rebuild.py、backup.py。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import OWNER, Desk, Line, Packet, arrival, desk, interrupted_after, only_bigger, talk, tier
from test_rule19_decisions_kept import act
from test_rule22_withdraw import derived, differences
from test_rule28c_hints_tell_the_truth import reported

SWAPPED = ("ledger", "l3", "vectors", "archive", "archive-test", "soft")  # 账本这一摊（开发说明“换版本”）
HELD = ("ledger/prod.db", "l3/l3.db", "vectors/vectors.db")
LATE = Packet(6, (Line(45, OWNER, arrival("12-11")),), stamp="2345")


def files(root: Path, *, only: tuple[str, ...] | None = None) -> dict[str, bytes]:
    """一个目录底下的文件（锁文件、SQLite 的 -wal、-shm 不算）；only 给了的只看这几个子目录。"""
    if not root.exists():
        return {}
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file() and not path.name.endswith(("-wal", "-shm", ".lock"))
            and (only is None or path.relative_to(root).parts[0] in only)}


def build_aside(here: Desk) -> tuple[Path, Path, dict]:
    """拍快照、在旁边建一套新的；回（快照，新的一套，重建的报告）。重建有要看的（比如换上以后有缺口不报了）退出码 1，照样建完了。"""
    staging, built, report = here.root / "staging", here.root / "built", here.root / "rebuild.json"
    here.must("backup", "--to", str(staging))
    code = here.run("rebuild", "--from", str(staging), "--to", str(built), "--fake", "--fake-embeddings", "--json", str(report))
    found = json.loads(report.read_text(encoding="utf-8"))
    assert code in (0, 1) and found["finished"], here.transcript()
    return staging, built, found


def swap(here: Desk, staging: Path, built: Path) -> int:
    return here.run("release", "swap", "--with", str(built), "--park", str(here.root / "park"), "--snapshot", str(staging), "--wait", "1")


# ---------- a：全成或全退 ----------


@tier(ci=0, cap=60)  # 挪不动的那一种要等十秒（挪的那一步至少再试十秒）
@given(chosen=talk(), trouble=st.sampled_from(("没事", "拍快照以后又收了包", *HELD)))
@example(chosen=[Packet(2, (Line(45, OWNER, arrival("12-03")),))], trouble="拍快照以后又收了包")  # d487bf3：拍快照以后变了（CI 只跑这一组；挪不动的要等十秒，放中档）
def test_a_a_swap_is_all_or_nothing(template: Path, chosen: list[Packet], trouble: str) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        staging, built, _ = build_aside(here)
        if trouble == "拍快照以后又收了包":
            here.deliver([LATE])
            here.write()
        before, new = files(here.data), files(built, only=SWAPPED)
        handle = (here.data / trouble).open("rb") if trouble in HELD else None
        try:
            code = swap(here, staging, built)
        finally:
            if handle is not None:
                handle.close()
        event(f"{trouble} → {code}")
        assert code in (0, 1, 5), f"{trouble}：对调退出码 {code}\n{here.transcript()}"
        assert not (here.data / "logs" / "release-swap-broken.json").exists(), f"{trouble}：记了“挪到一半”\n{here.transcript()}"
        after = files(here.data)
        if code != 0:
            assert trouble != "没事", f"什么事都没出，对调却退出码 {code}\n{here.transcript()}"
            changed = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
            assert not changed, f"{trouble}：没换成（{code}），数据目录却变了：{changed[:8]}\n{here.transcript()}"
            assert not files(here.root / "park"), f"{trouble}：没换成，放换下来的地方却有东西"
            return
        assert trouble == "没事", f"{trouble}：照说该换不成，却换了\n{here.transcript()}"
        assert files(here.data, only=SWAPPED) == new, "换上以后账本这一摊不是新建的那一套"
        assert files(here.root / "park") == {name: data for name, data in before.items() if name.split("/")[0] in SWAPPED}, \
            "换下来的不是原来那一套（或者被改过）"
        kept = ("inbox", "logs", "failed")
        assert {name: data for name, data in after.items() if name.split("/")[0] in kept and not name.startswith("logs/")} == \
               {name: data for name, data in before.items() if name.split("/")[0] in kept and not name.startswith("logs/")}, "收件目录被动了"


# ---------- b：人做过的事换上以后都在 ----------


def human_state(here: Desk) -> dict[str, object]:
    """人做过的事：冻结的、定过的待确认（编号、定成什么）、撤回记录里的包；巡检报的 daily 缺口（标过“看过了”的不报）。"""
    items = reported(json.loads(here.outputs[-1].split("\n", 1)[1])) if here.run("patrol", "--json") in (0, 1) else []
    return {
        "冻结的事实": sorted(row[0] for row in here.rows("SELECT fact_id FROM facts WHERE frozen = 1 AND withdrawn_at IS NULL")),
        "冻结的关系": sorted(row[0] for row in here.rows("SELECT relation_id FROM relations WHERE frozen = 1 AND withdrawn_at IS NULL")),
        "定过的": sorted((row["code"], row["decision"]) for row in here.rows("SELECT code, decision FROM review_queue WHERE decided_at IS NOT NULL")),
        "撤回的包": sorted(row[0] for row in here.rows("SELECT packet_id FROM withdrawn_packets")),  # 撤回记录（重建时撤回了的包不收）
        "缺口": sorted(gap_of(item) for item in items if item["kind"] == "daily_gap"),
    }


GAP = re.compile(r"^(\S+) 的 daily 包有缺口：(\S+) 到 (\S+)$")


def overlaps(one: tuple[str, str, str], other: tuple[str, str, str]) -> bool:
    """两段缺口（同一个来源）有重叠或者首尾相接（时刻都是东八区的写法，照字比）。"""
    return one[0] == other[0] and one[1] <= other[2] and other[1] <= one[2]


def gap_of(item: dict) -> tuple[str, str, str]:
    """巡检报的一段缺口：（来源，从，到）。"""
    found = GAP.match(item["message"])
    assert found, item
    return found.group(1), found.group(2), found.group(3)


ACTIONS = ("freeze", "decide", "withdraw", "ack")


FROZEN_ACKED_WITHDRAWN = [Packet(2, (Line(45, OWNER, arrival("12-03")),)), Packet(4, (Line(45, OWNER, arrival("12-09")),)),
                          Packet(5, (Line(45, OWNER, arrival("12-11")),))]


@tier(ci=0, cap=80)  # CI 只跑点名的那一组（重建一回十几秒）
@given(chosen=talk(max_days=4), steps=st.lists(st.tuples(st.sampled_from(ACTIONS), st.integers(0, 99),
                                                         st.sampled_from(("frozen", "new", "both"))), max_size=4))
@example(chosen=FROZEN_ACKED_WITHDRAWN, steps=[("freeze", 0, "frozen"), ("ack", 0, "frozen"), ("decide", 0, "new"), ("withdraw", 2, "frozen")])
def test_b_what_people_did_survives_a_rebuild_and_swap(template: Path, chosen: list[Packet], steps: list) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        done = []
        for action, pick, keep in steps:
            if action == "ack":
                here.run("patrol", "--json")
                gaps = sorted(item["ref"] for item in reported(json.loads(here.outputs[-1].split("\n", 1)[1])) if item["kind"] == "daily_gap")
                if gaps:
                    here.must("patrol", "--ack", gaps[pick % len(gaps)])
                    done.append(f"看过了 {gaps[pick % len(gaps)]}")
                continue
            what = act(here, action, pick, keep)
            if what:
                done.append(what)
                here.write()
        want = human_state(here)
        staging, built, report = build_aside(here)
        silenced = sorted(tuple(gap) for gap in report["libraries"]["prod"]["acks_silenced"])
        assert set(silenced) <= set(want["缺口"]), f"重建说不报了的 {silenced}，换以前巡检报的是 {want['缺口']}"
        assert bool(silenced) <= (report["exit"] == 1 and bool(report["attention"])), f"有缺口不报了，重建没拦一回：{report}"
        code = swap(here, staging, built)
        assert code == 0, f"对调退出码 {code}\n{here.transcript()}"
        got = human_state(here)
        old_gaps, new_gaps = [gap for gap in want.pop("缺口") if gap not in silenced], got.pop("缺口")
        event(f"做了 {len(done)} 件" + ("，有缺口不报了" if silenced else "") + ("，缺口变了样" if old_gaps != new_gaps else ""))
        different = {name: (want[name], got[name]) for name in want if want[name] != got[name]}
        assert not different, f"做过 {done}，重建、对调以后变了：{different}\n{here.transcript()}"
        # 没看过的缺口可以并成一段（撤回了的 daily 包旧账本里算收到过，重建不收它：挨着它的几段连起来，照报，重建报告里记在 reshaped），
        # 可不能悄悄没了，也不能凭空多出一段
        for gap in old_gaps:
            assert any(overlaps(gap, other) for other in new_gaps), f"没看过的缺口 {gap} 换上以后不报了，重建也没列出来：{new_gaps}"
        for gap in new_gaps:
            assert any(overlaps(gap, other) for other in old_gaps), f"换上以后多出一段缺口 {gap}，换以前没有：{old_gaps}"


# ---------- c：代码比账本旧：说清楚，一个字节不动 ----------

SAYS_NEWER = "比代码新"
OLDER_CODE = (["intake"], ["review", "--library", "prod"], ["review", "--library", "prod", "--export", "{root}/decisions.json"], ["patrol"],
              ["withdraw", "--library", "prod", "--packet", "{packet}"], ["entities", "--library", "prod", "--proposals", "--json"],
              ["freeze", "--library", "prod", "--fact", "F0"])
# 毛病 11：这几条说反了（叫人跑 init、收件把账本升上去），备份只说导不出来；查询五个工具答“原文层连不上”（以后要修「定型 U2」第 2 条）
SAYS_IT_WRONG = (["extract", "--library", "prod", "--fake"], ["write", "--library", "prod", "--fake", "--fake-embeddings"],
                 ["windows", "--library", "prod"], ["audit", "--library", "prod", "--summary"], ["backup", "--to", "{root}/staging"], ["query"])


def newer_ledger(here: Desk, ahead: int) -> bytes:
    """把账本的版本号改成比代码新 ahead 版（换回旧代码、账本没换回来的样子），回改完的账本。"""
    import sqlite3

    conn = sqlite3.connect(here.ledger_path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        conn.execute(f"PRAGMA user_version = {version + ahead}")
        conn.commit()
    finally:
        conn.close()
    return here.ledger_path.read_bytes()


def older_code_says_so(here: Desk, command: list[str], ahead: int, packet: str) -> None:
    before = newer_ledger(here, ahead)
    if command == ["query"]:
        said = json.dumps(here.query("raw_search", {"query": "到港"}), ensure_ascii=False)
        refused = '"ok": false' in said
    else:
        code = here.run(*(part.format(root=here.root, packet=packet) for part in command))
        said, refused = here.outputs[-1], code != 0
    assert here.ledger_path.read_bytes() == before, f"代码比账本旧，{' '.join(command)} 却改了账本"
    assert refused, f"代码比账本旧（账本新 {ahead} 版），{' '.join(command)} 照样做了\n{said}"
    assert SAYS_NEWER in said, f"代码比账本旧（账本新 {ahead} 版），{' '.join(command)} 没说清楚：{said[-300:]}"


@tier(ci=3)
@given(chosen=talk(max_days=2), command=st.sampled_from(OLDER_CODE), ahead=st.integers(1, 5))
def test_c_code_older_than_the_ledger_says_so_and_touches_nothing(template: Path, chosen: list[Packet], command: list[str],
                                                                  ahead: int) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        event(command[0])
        older_code_says_so(here, command, ahead, chosen[0].packet_id)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="属性测试-毛病 11：账本比代码新时，extract、write、windows、audit 说“账本"
                                                             "不是最新的版本：先跑一次 javmem init（或者收件）把账本升上去”（说反了），"
                                                             "备份只说“导不出来（LedgerError）”；查询答“原文层连不上”（以后要修「定型 U2」第 2 条）")
@pytest.mark.parametrize("command", SAYS_IT_WRONG, ids=lambda command: command[0])
def test_c_these_say_it_wrong(template: Path, command: list[str]) -> None:
    with desk(template) as here:
        first = Packet(2, (Line(45, OWNER, arrival("12-03")),))
        here.deliver([first])
        here.write()
        older_code_says_so(here, command, 1, first.packet_id)


# ---------- d：重建断了再跑，接着建完，和一回建完一样 ----------


@dataclass
class Aside(Desk):
    """旁边建的那一套（它自己就是数据目录）。"""

    @property
    def data(self) -> Path:
        return self.root


@only_bigger  # 一组要建四回，半分钟上下：平时不跑，中档、深档跑
@tier(ci=1, cap=30)
@given(chosen=talk(max_days=3), calls=st.integers(1, 120))
def test_d_a_broken_rebuild_picks_up_where_it_stopped(template: Path, chosen: list[Packet], calls: int) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        staging = here.root / "staging"
        here.must("backup", "--to", str(staging))
        here.must("rebuild", "--from", str(staging), "--to", str(here.root / "clean"), "--fake", "--fake-embeddings")
        want = derived(Aside(here.root / "clean"))
        built = here.root / "built"
        with interrupted_after(calls, every=500) as fired:
            first = here.run("rebuild", "--from", str(staging), "--to", str(built), "--fake", "--fake-embeddings")
        event("断了" if fired[0] else "没断（这一回的活少）")
        assert first in (0, 1, 5), f"断在第 {calls} 回，重建退出码 {first}\n{here.transcript()}"
        again = here.run("rebuild", "--from", str(staging), "--to", str(built), "--fake", "--fake-embeddings")
        assert again in (0, 1), f"断了以后再跑一遍，退出码 {again}\n{here.transcript()}"
        got = derived(Aside(built))
        assert got == want, f"断在第 {calls} 回又接着建完，和一回建完的不一样：{differences(got, want)}"
        other = here.run("rebuild", "--from", str(staging), "--to", str(built), "--fake", "--fake-embeddings", "--caches", str(here.root / "clean"))
        assert other == 2, f"接着建时换了 --caches，退出码 {other}（该是 2）\n{here.transcript()}"
        assert derived(Aside(built)) == want, "换了 --caches 报 2 以后，建好的那一套变了"
