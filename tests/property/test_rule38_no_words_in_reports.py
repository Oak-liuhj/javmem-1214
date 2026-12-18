"""规38（属性测试）：报错、日志、状态、巡检输出、说好“只有编号和数”的那几份文件里，不带原话、不带密钥。

随机几包话，每包里塞一句只有它说过的话（带一个记号）和一句带密码的话；再投一个坏包（说话人那一格带方括号、正文里也有记号）。收件、抽、
写账、撤回一包、备份、恢复核对、巡检，把说好不带原文的那几样都留下来：写账、抽取的 --summary，撤回的 --report，备份、恢复核对、巡检的
--json，坏包旁边的 .error.txt，数据目录 logs/ 底下的文件。对照：哪一样里都没有记号、没有那句话、没有密码。

钉的老毛病：体检 bug 清单规38 那 14 条（报错里带原话、巡检带密钥、状态文件带本机路径这一类）。管的代码：各条命令写报告、写日志的那几处。
"""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import OWNER, Desk, Line, Packet, desk, talk, tier

from helpers import build_packet

MARK = "Quill 记号"
SECRET = "Kx7q-2031-wd"


def bad_packet_text() -> str:
    return build_packet(stamp="2031-03-09_2330", body=f"## 原话 · 09:45\n- [09:45] [我]：{MARK}坏包里的话。\n- [09:46 我：{MARK}也是坏的。\n",
                        created_at="2031-03-09T23:30:00+08:00", covers_from="2031-03-09T00:00:00+08:00", covers_to="2031-03-09T23:30:00+08:00",
                        domain="[business")


def outputs(here: Desk) -> dict[str, str]:
    found = {path.relative_to(here.root).as_posix(): path.read_text(encoding="utf-8", errors="replace")
             for path in sorted(here.root.rglob("*")) if path.is_file()
             and (path.suffix in (".json", ".txt") and path.parent.name in ("reports", "failed", "logs", "restored", "staging", "desk-bot")
                  or "logs" in path.parts)}
    found["命令行输出（--json 的）"] = "\n".join(text for text in here.outputs if "--json" in text.split("\n", 1)[0])
    return found


@tier(ci=8)
@given(chosen=talk(), gone=st.integers(0, 5))
def test_reports_logs_and_errors_carry_no_words_and_no_secrets(template: Path, chosen: list[Packet], gone: int) -> None:
    marked = [Packet(packet.day, (*packet.lines, Line(47, OWNER, f"{MARK}{packet.day}号说的话。"), Line(48, OWNER, f"门禁密码是 {SECRET}。")),
                     stamp=packet.stamp) for packet in chosen]
    with desk(template) as here:
        reports = here.root / "reports"
        reports.mkdir()
        here.drop_bytes("desk-bot", "2031-03-09_2330_desk-bot.md", bad_packet_text().encode("utf-8"))
        here.deliver(marked)
        here.must("extract", "--library", "prod", "--fake", "--summary", str(reports / "extract.json"))
        here.must("write", "--library", "prod", "--fake", "--fake-embeddings", "--summary", str(reports / "write.json"))
        packet_id = marked[gone % len(marked)].packet_id
        here.must("withdraw", "--library", "prod", "--packet", packet_id, "--report", str(reports / "withdraw.json"))
        staging = here.root / "staging"
        here.run("backup", "--to", str(staging), "--json")
        here.run("restore-check", "--from", str(staging), "--to", str(here.root / "restored"), "--json")
        here.run("patrol", "--json")
        found = outputs(here)
        event(f"看了 {len(found)} 样")
        for name, text in found.items():
            for words in (MARK, "说的话", "坏包里的话", SECRET, "Kx7q"):
                assert words not in text, f"{name} 里带着“{words}”：{text[max(0, text.find(words) - 80): text.find(words) + 80]!r}"
        assert any(name.endswith(".error.txt") for name in found), "坏包没留说明，这个例子没查到报错那一样"
        json.loads((reports / "write.json").read_text(encoding="utf-8"))
