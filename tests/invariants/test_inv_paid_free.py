"""隐式不变量（第六节随机那张归这边的）：花钱的调用和不花钱的分得开。

规矩：token 账（logs/token-ledger.csv）里花钱的（调云上的模型）和不花钱的（本机模型、本机向量服务）记在一起，封顶只该算
花钱的。账里没有“花不花钱”这一栏，分开全靠标签的写法：
- 一轮每回抽取的封顶（--budget）只数标签一字不差的那几行（TokenLedger.used）；每天的封顶只数整个标签正好是
  `cycle-库-日子-时刻`（可以再带一个“-数”）的（cycle.day_used 的 TAG）；
- 本机那几样在一轮的标签后面再加一截：预处理 B 加 `-b4`（PRE_B_VERSION），判断 C、进图前检查的本机那一档加判断的版本
  （`-c1`、`-f1`），写账、同步主图算向量的加 `-vectors`。这一截只要变成全是数字（比如版本写成 `-2`），就会被每天的封顶
  当成一轮自己的行算进去——体检记的“只靠标签的拼法”。

怎么证：
- 记 token 账的地方是有限的：扫一遍源码（只看源码，不跑），凡是往账里追加一行、带着 tag 和 purpose 的，都要在 WRITERS
  里写清是花钱的还是本机的、标签怎么来的。以后加一种新调用不来这里登记，测试就红（体检说“加一种新调用”是这条最可能破的地方）。
- 标签的写法全走：两个库 × 一轮的标签（不带数、带 -2 到 -12）× 本机那几截（照代码里的常量拼），花钱的那个都让每天的
  封顶认，本机的一个都不认；再拿真的 TokenLedger、day_used 在一本编的账上算，只数到花钱的那几行。
"""

from __future__ import annotations

import ast
import itertools
from datetime import datetime, timedelta, timezone
from pathlib import Path

from javmem.application.extraction.preb import PRE_B_VERSION
from javmem.application.extraction.precheck import FACTS
from javmem.application.extraction.reljudge import RELATIONS
from javmem.application.operations import cycle
from javmem.shared.runtime.usage import TokenLedger

ROOT = Path(__file__).resolve().parents[2]
PAID, LOCAL, APART = "花钱，算进封顶", "本机，不算进封顶", "另记一个标签，不在一轮里"

# (文件, 函数) → (哪一种, 标签怎么来的)
WRITERS: dict[tuple[str, str], tuple[str, str]] = {
    ("src/javmem/application/extraction/extract.py", "ModelRun.record"): (PAID, "抽取（连复核、判断 C 第二档）调模型，标签就是这一回的（一轮的 cycle-库-日子-时刻）"),
    ("src/javmem/application/extraction/preb.py", "PreB._record"): (LOCAL, "预处理 B 问本机模型：这一回的标签加 -b4"),
    ("src/javmem/application/extraction/preb.py", "PreB._record_embed"): (LOCAL, "预处理 B 问本机向量服务：同上"),
    ("src/javmem/application/extraction/reljudge.py", "_LocalRun._record"): (LOCAL, "判断 C、进图前检查的本机那一档：这一回的标签加判断的版本"),
    ("src/javmem/interfaces/extraction/write.py", "_cmd_write.record"): (LOCAL, "写账算向量：一轮给的标签加 -vectors"),
    ("src/javmem/application/graph/hook.py", "embedding_recorder.record"): (LOCAL, "同步主图给关系算向量：用写账那一回的标签（一轮里带 -vectors）"),
    ("src/javmem/application/governance/share.py", "_fill.record"): (APART, "点名共享算向量：标签 share-库"),
    ("src/javmem/application/comparison/graph.py", "Recorder.record"): (APART, "Graphiti 支线：自己的标签，平时不跑"),
    ("src/javmem/application/operations/versions.py", "_probe_recorder.record"): (APART, "javmem versions 的探针：自己的标签"),
}
LOCAL_SUFFIXES = (f"-{PRE_B_VERSION}", f"-{RELATIONS.version}", f"-{FACTS.version}", cycle.VECTOR_SUFFIX)


def ledger_writers() -> set[tuple[str, str]]:
    """源码里往 token 账追加一行（.append({... "tag": …, "purpose": …})）的地方：(文件, 所在的函数)。"""
    found: set[tuple[str, str]] = set()
    for folder in ("src/javmem", "extra/src/javmem"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if "purpose" not in text:  # 没提 purpose 的不可能往 token 账里记（省得逐个解析）
                continue
            tree = ast.parse(text)
            names: list[str] = []

            def visit(node: ast.AST) -> None:
                named = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                if named:
                    names.append(node.name)  # type: ignore[attr-defined]
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append"
                        and node.args and isinstance(node.args[0], ast.Dict)):
                    keys = {key.value for key in node.args[0].keys if isinstance(key, ast.Constant)}
                    if {"tag", "purpose"} <= keys:
                        found.add((path.relative_to(ROOT).as_posix(), ".".join(names)))
                for child in ast.iter_child_nodes(node):
                    visit(child)
                if named:
                    names.pop()

            visit(tree)
    return found


def test_every_ledger_writer_is_listed() -> None:
    """记 token 账的地方和 WRITERS 一处不差：新加的要写清花不花钱、标签怎么来的；删了的从单子上拿掉。"""
    found = ledger_writers()
    assert found - set(WRITERS) == set(), f"新的记账的地方，在 WRITERS 里写清花不花钱、标签怎么来的：{sorted(found - set(WRITERS))}"
    assert set(WRITERS) - found == set(), f"单子上有、源码里没有了：{sorted(set(WRITERS) - found)}"


def cycle_tags() -> list[str]:
    """一轮的标签的各种样子（照真的 new_tag 起）：两个库 × 同一时刻第一回、第二回到第十二回。"""
    moment = datetime(2031, 3, 7, 6, 30, 2, tzinfo=timezone(timedelta(hours=8)))
    found = []
    for library in ("prod", "test"):
        used: set[str] = set()
        for _ in range(12):
            tag = cycle.new_tag(library, moment, used)
            used.add(tag)
            found.append(tag)
    return found


def test_local_tags_never_count_as_paid() -> None:
    """花钱的标签每天的封顶都认；一轮标签加上本机那一截（各种样子全排），每天的封顶一个都不认，也不和花钱的撞上。"""
    tags = cycle_tags()
    assert all(cycle.TAG.fullmatch(tag) for tag in tags), [tag for tag in tags if not cycle.TAG.fullmatch(tag)]
    local = [tag + suffix for tag, suffix in itertools.product(tags, LOCAL_SUFFIXES)]
    assert not [tag for tag in local if cycle.TAG.fullmatch(tag)], "本机的标签被当成一轮自己的了"
    assert not set(local) & set(tags)


def test_sums_count_only_the_paid_rows(tmp_path: Path) -> None:
    """一本编的账：一轮的标签记两行花钱的，本机那几截各记一行。真的 TokenLedger.used 和 day_used 只数到花钱的两行。"""
    ledger = TokenLedger(tmp_path / "token-ledger.csv")
    paid = cycle_tags()[0]
    at = "2031-03-07T06:31:00+08:00"
    for tokens in (1000, 2000):
        ledger.append({"at": at, "tag": paid, "purpose": "l3_extract", "status": "ok", "input_tokens": tokens, "output_tokens": 10})
    for suffix in LOCAL_SUFFIXES:
        ledger.append({"at": at, "tag": paid + suffix, "purpose": "local", "status": "ok", "input_tokens": 50_000, "output_tokens": 0})
    assert ledger.used(paid) == 3020
    now = datetime(2031, 3, 7, 18, 30, tzinfo=timezone(timedelta(hours=8)))
    total, seen = cycle.day_used(ledger, now)
    assert total == 3020 and seen == {paid}
