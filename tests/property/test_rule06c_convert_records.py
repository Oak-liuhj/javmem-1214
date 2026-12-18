"""规6c（属性测试）：1.2 转换：改正、撤回、时间（越界、没时区、空串）、拆开的包，话不丢不重；拆开处首尾相接；改正写不进去的，
被改的那条照留。

随机一个 1.2 包（编的话）：几条原话，时间随机（好的、空串、没写时区、读不了的）；再随机几条改正（指着前面一条，新的话；有的
时间读不了、有的是空话，写不进去）、撤回（指着前面一条）。跑 javmem convert-1.2（--max-chars 随机，有的小到要拆成几包）。

对照（照开发说明“1.2 转换器”那一节）：写进包的话正好是这几样，每样一回：时间读得了（空串用 observed_at，没时区的按包的时区）、
有字、不是撤回、没被撤回、没被“写得进去的改正”改掉的；拆成几包的，后一包接着前一包（continues），中间没有缝：后一包的 covers_from
不晚于前一包的 covers_to（一般正好相等；没写时间的那句用了 observed_at、排在早的话前面时，后一包的 covers_from 往前挪，两包叠着）。

钉的老毛病：体检 bug 清单规6 的 c（10/11/26 改正记录、14/27/28 时间、15 拆开处覆盖区间）。管的代码：convert12.py。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import tier

TIMES = ("好的", "空串", "没时区", "读不了")


def when(kind: str, minute: int) -> str | None:
    return {"好的": f"2031-03-02T10:{minute:02d}:00+08:00", "空串": "", "没时区": f"2031-03-02T10:{minute:02d}:00",
            "读不了": "2031-13-45T99:00:00+08:00"}[kind]


def record(record_id: str, sequence: int, text: str, time_kind: str, minute: int, **extra: object) -> dict:
    return {"record_id": record_id, "sequence": sequence, "role": "user" if sequence % 2 else "assistant", "content_type": "message",
            "content_kind": "original", "representation": "verbatim_excerpt", "text": text, "occurred_at": when(time_kind, minute),
            "observed_at": "2031-03-02T23:30:00+08:00", "finality": "final", "truncated": False, "delivery_role": "new",
            "operation": "append", **extra}


@st.composite
def batches(draw: st.DrawFn) -> tuple[list[dict], list[str]]:
    """（1.2 的记录，该写进包的话）。"""
    records: list[dict] = []
    count = draw(st.integers(2, 7))
    for number in range(count):
        records.append(record(f"r{number + 1}", number + 1, f"原话第 {number + 1} 句：风筝队第 {number + 1} 批到了。",
                              draw(st.sampled_from(TIMES)), number + 1))
    sequence = count
    for number in range(draw(st.integers(0, 3))):
        target = draw(st.sampled_from([one["record_id"] for one in records]))
        sequence += 1
        if draw(st.booleans()):
            text = "" if draw(st.integers(0, 4)) == 0 else f"改正第 {number + 1} 条：风筝队那批改到下周。"
            records.append(record(f"k{number + 1}", sequence, text, draw(st.sampled_from(TIMES)), 30 + number,
                                  operation="correct", supersedes=[{"item_id": target}]))
        else:
            records.append(record(f"x{number + 1}", sequence, f"撤回第 {number + 1} 条", "好的", 40 + number, operation="retract",
                                  supersedes=[{"item_id": target}]))
    usable = {one["record_id"] for one in records
              if one["operation"] != "retract" and one["text"].strip() and one["occurred_at"] != when("读不了", 0)}
    superseded = {target["item_id"] for one in records for target in one.get("supersedes", [])
                  if one["operation"] == "retract" or one["record_id"] in usable}
    written = [one["text"] for one in records if one["record_id"] in usable and one["record_id"] not in superseded]
    return records, written


def package(records: list[dict]) -> dict:
    return {"schema_version": "1.2", "package_id": "desk-daily-901", "synthetic": True, "packaged_at": "2031-03-02T23:30:00+08:00",
            "source": {"source_tool": "demo_chat", "exported_by": "property-test", "origin_environment": "cloud",
                       "packaging_environment": "local", "session_id": "demo-session-901", "parent_session_id": None, "task_id": None},
            "coverage": {"description": "编的", "window_start": "2031-03-01T23:30:00+08:00", "window_end": "2031-03-02T23:30:00+08:00",
                         "completeness": "partial", "content_types": ["conversation_excerpt"], "gaps": []},
            "continuity": {"stream_id": "demo-stream", "previous_package_id": None, "mode": "supplement"},
            "raw_records": records, "summaries": [], "fact_candidates": [], "attachments": [], "redactions": []}


ROW = re.compile(r"^- \[[^\]]+\] [^：]+：(.*)$")
FIELD = re.compile(r"^(packet_id|continues|covers_from|covers_to): ?(.*)$", re.MULTILINE)


@tier(ci=8, cap=300)  # 一个例子起一个子进程，一秒半
@given(batch=batches(), max_chars=st.sampled_from((0, 20000, 60, 90)))
def test_converted_lines_are_exactly_what_survives(template: Path, batch: tuple[list[dict], list[str]], max_chars: int) -> None:
    records, written = batch
    root = Path(tempfile.mkdtemp(prefix="cv"))
    try:
        (root / "in").mkdir()
        (root / "in" / "desk-daily-901.json").write_text(json.dumps(package(records), ensure_ascii=False), encoding="utf-8")
        (root / "convert.yaml").write_text("rules:\n  - match: '^desk-'\n    source: desk-bot\n    framework: demo-chat\n"
                                           "    domain: [business]\nsystem_speaker: 系统\n", encoding="utf-8")
        done = subprocess.run([sys.executable, "-X", "utf8", "-m", "javmem", "convert-1.2", str(root / "in"), "--config", str(root / "convert.yaml"),
                               "--out", str(root / "out"), "--env", "test", "--max-chars", str(max_chars)], capture_output=True, text=True,
                              encoding="utf-8", env={**os.environ, "JAVMEM_SOURCES_FILE": str(template / "sources.yaml")})
        packets = [path.read_text(encoding="utf-8") for path in sorted((root / "out").rglob("*.md"))] if (root / "out").exists() else []
        if not written:
            assert done.returncode in (0, 1) and not any(ROW.match(line) for packet in packets for line in packet.splitlines()), done.stdout
            return
        assert done.returncode == 0, done.stdout + done.stderr
        got = [found.group(1) for packet in packets for line in packet.splitlines() if (found := ROW.match(line))]
        event(f"该写 {len(written)} 句，拆成 {len(packets)} 包")
        assert sorted(got) == sorted(written), f"写进包的：{got}\n该是：{written}\n记录：{records}"
        heads = [dict(FIELD.findall(packet)) for packet in packets]
        by_id = {head["packet_id"]: head for head in heads}
        for head in heads:  # 拆开的几包：后一包接着前一包，中间没有缝（可以叠：后一包开头的话比前一包末尾早的，covers_from 往前挪）
            previous = by_id.get(head.get("continues", "").strip())
            if previous is not None:
                assert head["covers_from"] <= previous["covers_to"], f"拆开处有缝：{previous['covers_to']} → {head['covers_from']}"
    finally:
        shutil.rmtree(root, ignore_errors=True)
