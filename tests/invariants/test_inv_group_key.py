"""隐式不变量（第六节随机那张归这边的）：事实的每一列都只由它的说法算出来——group_key 也一样（INV-K-1，D342 修的）。

规矩（write.py 开头那一段：事实的各列都从它的说法算出来，判新旧按组 group_key）：一条事实的 group_key 就是照它现在的
范围、主体、属性算的那一个（merge.group_key）。group_key 不对，这条事实就进错了组（或者不进组）：判新旧时拿不到它，
“现在是多少”会答出两个，或者被不相干的替代。

体检时随机写、比两本账，“值可以空”的那种 17 组对不上，全是 group_key：没有值的事实照“范围 + 主体 + 原文”认同一条，属性
不在键里，同一句话两处抽成不同的属性也并成一条；事实的属性跟着说法变，group_key 只在第一次插进来时算了一回。现在没有值的键里
也有属性：属性不一样的是两条，各在各的组里。

怎么证（情形是有限的，全走）：两包话说同一句（同一个人、同一句原文、都没有值），假 L3 给两处说法各配一个属性（没有、
工作单位、职务，九种），两种先后写（先第一包、先第二包，各写到账上）。写完：
- 每一条事实的 group_key 等于照它自己这一行的范围、主体、属性现算的那一个；
- 属性一样的是一条、两处证据；不一样的是两条，各带自己那一处的证据，谁也不替代谁；
- 两种先后写出来的账一样；
- 后来同一个属性又说了别的，只换掉那个属性的那一条。
再看整本重建：以前的代码写的账（没有值的编号里没有属性，两种属性并成一条），冻结的那一条导回来，落在属性一样的那一条上；那一条的包
没了的，落在同一句话的另一条上，不报错。
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Mapping
from pathlib import Path

import helpers
import pytest
from helpers import World
from inv_scope import FULL
from test_write import day_packet, deliver, l3_fact, write

from javmem.application.extraction import write as write_module
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import freeze
from javmem.domain.extraction.merge import _sha, group_key, key_text, merge_key, scope_key
from javmem.domain.extraction.normalize import Scope
from javmem.domain.extraction.window import Window
from javmem.shared.runtime.config import Settings

LINE, LATER = "老周在示例物流上班。", "老周改去示例快递上班了。"
TEXTS = {LINE: "周建华在示例物流上班", LATER: "周建华改去示例快递上班了"}
TEXT = TEXTS[LINE]
ZHOU = {"key": "e1", "mention": "老周", "name": "周建华", "type": "人"}
ATTRIBUTES = (None, "工作单位", "职务")
PAIRS = list(itertools.product(ATTRIBUTES, repeat=2))
DAYS = ("2031-03-07", "2031-03-08", "2031-03-09")
IDS = [f"{day}_2330_desk-bot" for day in DAYS]


def new_world(root: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """照 pytest 的 world 夹具的样子自己搭一个（那个夹具一条测试只给一个）。"""
    (root / "data").mkdir(parents=True)
    for name, text in (("sources", helpers.SOURCES_YAML), ("access", helpers.ACCESS_YAML)):
        (root / f"{name}.yaml").write_text(text, encoding="utf-8")
        monkeypatch.setenv(f"JAVMEM_{name.upper()}_FILE", str(root / f"{name}.yaml"))
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(root / "data"))
    return World((root / "data").resolve(), Settings.from_env())


def extractor(by_packet: Mapping[str, str | None]) -> object:
    """假 L3：每个窗口那一句抽成一条事实（主体老周、没有值），属性照包给。"""
    def extract(window: Window) -> Mapping[str, object]:
        facts = [l3_fact(window, line.text.rstrip("。"), TEXTS[line.text], subject="e1", attribute=by_packet[line.packet_id],
                         entities=[{"key": "e1", "role": "subject"}]) for line in window.targets if line.text in TEXTS]
        return {"entities": [ZHOU] if facts else [], "facts": facts, "relations": []}
    return extract


def say(world: World, attributes: tuple[str | None, ...], order: tuple[int, ...], lines: tuple[str, ...] = (LINE, LINE, LATER)) -> None:
    """几包话各说一句、各配一个属性，照 order 的先后各写一回账。"""
    for index in order:
        deliver(world, day_packet(DAYS[index], f"我：{lines[index]}"))
        write(world, extractor(dict(zip(IDS, attributes)))).close()


def facts(world: World) -> list[dict[str, object]]:
    """账上这一句写的事实：编号、属性、组、被谁替代、冻没冻、证据在哪几包。"""
    return [dict(row) for row in world.rows(
        "SELECT f.fact_id, f.attribute, f.content, f.subject_entity_id, f.scope_partitions, f.scope_sensitive, f.group_key, f.superseded_by,"
        " f.frozen, (SELECT group_concat(packet_id) FROM (SELECT packet_id FROM evidence WHERE fact_id = f.fact_id ORDER BY packet_id)) AS packets"
        " FROM facts AS f WHERE f.withdrawn_at IS NULL ORDER BY f.fact_id")]


def wrong_groups(rows: list[dict[str, object]]) -> list[str]:
    """group_key 不是照这一行的范围、主体、属性现算的。"""
    found = []
    for row in rows:
        scope = Scope(tuple(json.loads(str(row["scope_partitions"]))), tuple(json.loads(str(row["scope_sensitive"]))))
        if row["group_key"] != group_key(scope, row["subject_entity_id"], row["attribute"]):  # type: ignore[arg-type]
            found.append(f"{row['fact_id']}：属性 {row['attribute']!r}，group_key 是照{'没有组' if row['group_key'] is None else '别的'}记的")
    return found


def test_every_pair_of_attributes_in_both_orders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """两处说法的属性九种 × 两种先后，全走（平时走一样的一种、不一样的两种）：组都对，属性一样的一条、不一样的两条，两种先后一样。"""
    problems: list[str] = []
    for number, pair in enumerate(PAIRS if FULL else [("工作单位", "工作单位"), (None, "工作单位"), ("工作单位", "职务")]):
        written = []
        for order in ((0, 1), (1, 0)):
            world = new_world(tmp_path / f"w{number}-{order[0]}", monkeypatch)
            say(world, pair, order)
            written.append(facts(world))
        rows, label = written[0], f"{pair[0]!r}、{pair[1]!r}"
        problems += [f"{label}：{one}" for one in wrong_groups(rows) + wrong_groups(written[1])]
        if written[0] != written[1]:
            problems.append(f"{label}：两种先后写出来的账不一样：{written}")
        wanted = ([(pair[0], ",".join(IDS[:2]))] if pair[0] == pair[1] else [(pair[0], IDS[0]), (pair[1], IDS[1])])
        got = [(row["attribute"], row["packets"]) for row in rows]
        if sorted(got, key=str) != sorted(wanted, key=str) or any(row["superseded_by"] for row in rows):
            problems.append(f"{label}：该是 {wanted}，账上 {got}，替代 {[row['superseded_by'] for row in rows]}")
    assert not problems, f"{len(problems)} 处，头几处：{problems[:4]}"


def test_a_later_statement_replaces_only_its_own_attribute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """同一句话一处是工作单位、一处是职务；后来又说了一句工作单位的：只换掉工作单位那一条，职务那一条照旧。以前先写职务那一处的，两处
    并成一条、算在职务那一组里，后来这一句换不掉它。"""
    for order in ((0, 1, 2), (1, 0, 2)):
        world = new_world(tmp_path / f"w{order[0]}", monkeypatch)
        say(world, ("工作单位", "职务", "工作单位"), order)
        rows = {(row["attribute"], row["content"]): row for row in facts(world)}
        assert len(rows) == 3 and not wrong_groups(list(rows.values())), rows
        later = rows[("工作单位", TEXTS[LATER])]
        assert rows[("工作单位", TEXT)]["superseded_by"] == later["fact_id"]
        assert rows[("职务", TEXT)]["superseded_by"] is None and later["superseded_by"] is None


def test_the_key_tells_attribute_and_text_apart() -> None:
    """纯函数：属性、文字各是各的，接起来一样的也不是一条；没有属性的和以前同一个键（那些事实的编号不变）。"""
    scope = Scope(("business",), ())
    pairs = [(attribute, text) for attribute in (None, "职务", "务") for text in ("甲", "甲职", "甲职务")]
    assert len({merge_key(scope, "E1", attribute, None, text) for attribute, text in pairs}) == len(pairs)
    for text in ("甲", "甲职务"):
        assert merge_key(scope, "E1", None, None, text) == merge_key(scope, "E1", None, "乙", text) == old_key(scope, "E1", None, None, text)


def old_key(scope: Scope, subject_id: str | None, attribute: str | None, value: str | None, content: str, **rest: object) -> str:
    """l5-v13 以前的键：没有值的不看属性。"""
    if key_text(attribute) and key_text(value):
        return merge_key(scope, subject_id, attribute, value, content, **rest)  # type: ignore[arg-type]
    return _sha("javmem-fact-text", scope_key(scope), subject_id or "", key_text(content))


@pytest.mark.parametrize(("attributes", "had", "kept", "wanted"), [
    (("工作单位", "工作单位"), (0, 1), (0, 1), "工作单位"),  # 一种属性：编号变了，照证据认
    (("工作单位", None), (0, 1), (0, 1), "工作单位"),  # 原来的编号现在是没抽出属性的那一条：认属性一样的
    ((None, "工作单位"), (0, 1), (0, 1), None),
    (("工作单位", None), (0, 1), (1,), None),  # 属性一样的那一条的包没了：落在同一句话的另一条上
    (("工作单位", None), (0,), (1,), None),  # 原来的包没了，后来别的包说了同一句、没抽出属性，编号正好是原来那个：也落在它上面
])
def test_a_frozen_fact_written_by_old_code_lands_on_its_own_attribute(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, attributes: tuple[str | None, str | None], had: tuple[int, ...],
        kept: tuple[int, ...], wanted: str | None) -> None:
    """以前的代码写的账（had 那几包），几处并成一条、冻上，导出；新代码从原包重建（kept 是还在的那几包），导回：冻结的只有一条，是
    属性一样的那一条。"""
    with monkeypatch.context() as patched:
        patched.setattr(write_module, "merge_key", old_key)
        world = new_world(tmp_path / "old", patched)
        say(world, attributes, had)
        (only,) = facts(world)
        assert only["attribute"] == attributes[0] and only["packets"] == ",".join(IDS[index] for index in had), only
        freeze(world.settings, "prod", [str(only["fact_id"])])
        data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    again = new_world(tmp_path / "new", monkeypatch)
    say(again, attributes, kept)
    import_decisions(again.settings, "prod", data)
    rows = facts(again)
    assert [row["attribute"] for row in rows if row["frozen"]] == [wanted], rows
    assert len(rows) == len({attributes[index] for index in kept}) and not wrong_groups(rows), rows
