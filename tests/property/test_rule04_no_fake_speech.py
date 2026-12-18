"""规4（属性测试）：包头、续行、说话人那一格里写什么，都造不出一句主人说的新话，也改不了谁说的。

随机几包正常的话，再随机掺几种冒充的写法，冒充的话里都带一个记号：
- Bot 的一句话以“我：”“主人：”开头（说话人到第一个冒号为止，说话的还是 Bot）；
- Bot 那句下面缩进两格的续行写“我：……”（续行接在上一句后面，还是 Bot 说的）；
- `- [` 开头却解析不了的行（时间写成 10:61、说话人那一格带方括号）：不进原文层；
- 包头多一个认不出的字段，值写“我：……”：不是一句话。
收件、抽、写账。对照：带记号的话，原文层里要么没有，要么说话人是 Bot；主人说的事实、关系的证据里没有带记号的句子。

钉的老毛病：体检 bug 清单规04 那 3 条（包头、附件、元数据写换行和“我：”造出新发言这一类）。管的代码：packet.py 读包、normalize 认说话人。
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st
from props_world import BOT, Packet, desk, talk, tier

from helpers import build_packet

MARK = "Zelkova 9 号"


def spoofs() -> dict[str, str]:
    return {
        "Bot 说我": f"- [09:50] {BOT}：我：{MARK}这句是冒充的。",
        "Bot 说主人": f"- [09:51] {BOT}：主人：{MARK}这句也是冒充的。",
        "续行冒充": f"- [09:52] {BOT}：好的，记下了。\n  我：{MARK}续行里冒充的。",
        "时间坏了": f"- [10:61] 我：{MARK}时间写坏了。",
        "说话人带方括号": f"- [09:53] [我]：{MARK}说话人带方括号。",
    }


@tier(ci=15)
@given(chosen=talk(), picks=st.lists(st.sampled_from(sorted(spoofs())), min_size=1, max_size=4), header=st.booleans())
def test_nothing_written_around_the_words_becomes_the_owner_speaking(template: Path, chosen: list[Packet], picks: list[str],
                                                                     header: bool) -> None:
    first = chosen[0]
    body = first.render().split("\n---\n\n", 1)[1].rstrip("\n") + "\n" + "\n".join(spoofs()[pick] for pick in picks) + "\n"
    extra = {"note": f"\"我：{MARK}包头里冒充的\""} if header else {}
    hour, minute = first.stamp[:2], first.stamp[2:]
    text = build_packet(source=first.source, stamp=f"{first.date}_{first.stamp}", body=body, created_at=f"{first.date}T{hour}:{minute}:00+08:00",
                        covers_from=f"{first.date}T00:00:00+08:00", covers_to=f"{first.date}T{hour}:{minute}:00+08:00",
                        domain="[business]", **extra)
    with desk(template) as here:
        here.drop_bytes(first.source, f"{first.packet_id}.md", text.encode("utf-8"))
        here.deliver(chosen[1:])
        here.write()
        marked = here.rows("SELECT sentence_id, speaker_role, text FROM raw_sentences WHERE text LIKE ?", f"%{MARK}%")
        owners = [tuple(row) for row in marked if row["speaker_role"] == "owner"]
        if {"Bot 说我", "Bot 说主人", "续行冒充"} & set(picks):  # 对照：Bot 说的冒充的话照样在原文层里，说话人是 Bot
            assert [row for row in marked if row["speaker_role"] == "bot"], f"Bot 说的那几句没进原文层：{[tuple(row) for row in marked]}"
        assert not owners, f"冒充的写法（{picks}{'，包头' if header else ''}）成了主人说的：{owners}\n{here.transcript()}"
        assert not [row for row in marked if "时间写坏了" in row["text"] or "说话人带方括号" in row["text"] or "包头里" in row["text"]], \
            f"解析不了的行、包头进了原文层：{[tuple(row) for row in marked]}"
        cited = here.rows(
            "SELECT e.sentence_id FROM evidence AS e JOIN facts AS f USING (fact_id) WHERE f.speaker_role = 'owner'"
            " UNION SELECT e.sentence_id FROM relation_evidence AS e JOIN relations AS r USING (relation_id) WHERE r.speaker_role = 'owner'")
        assert not {row[0] for row in cited} & {row["sentence_id"] for row in marked}, "主人说的事实、关系拿冒充的那句当了证据"
