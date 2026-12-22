"""规31（属性测试）：新 Bot 自动拟的配置不会比原来的区宽；写几份配置要么全成、要么一份都不动；拼出来的命令里名字原样。

随机一份现有配置（编的）：几个区，每个区零到两个来源（能带的敏感标记、转换规则整包打的标记随机），同名身份随机（只看自己的区、
看得宽、带标记、全看、测试库的，或者没有），Bot 名单一个区一条。再随机来一个新 Bot：流的编号（新的、撞已登记的、撞已有规则前缀的）、
Bot 的名字（新的、和名单里的显示名一样的、带引号的）、随机带 --zone、--same-as。先只打出来拿指纹，再 --yes --confirm 指纹。
对照（照 javmem.application.operations.newbot 开头写的规矩，配置都照 YAML 读）：

- a：退出码只有 0、2。报 2 的：四份配置一字节不差，不留拷贝。成了的：原来的身份一个都没变；新来源进的区不是 general，登记成
  正式库；新 Bot 用的身份（和区同名）看得到这个区、看得到新规则整包打的标记；没写 --same-as 的，这个身份只看这个区和 general、
  不带标记；新规则整包打的标记不比这个区原来的规则少，新来源能带的不比这个区原来的来源少；原来每一条流、单子上的流，包号照转换
  配置认（头一条对上的规则），还是认给原来那一条来源，新流的包认给新来源。
- b：写的时候随机一份换不上（只读）：报 2，四份配置一字节不差。
- c：小帮手单子上记的 Bot 名字随机带单引号、四种弯引号、分号、空格、美元符：巡检（patrol --json）让人跑的那一行命令，照 PowerShell 的单引号读回来，
  名字原样，后面紧跟着的是空格（没有被截断、拼进别的东西）。

钉的老毛病：`3a70149`（区名撞上已有身份，借来看得更宽的身份；写配置中途断了留半截；名字没加单引号）、`c52b5c5`（四个弯引号
没转义；换上失败留个空）、`868204f`（错认成同一个 Bot 借宽身份）、`54923b3`（进已有的区，新规则的标记比原来少）、`9b5503a`
（新 Bot 的身份看不到自己平台的包）。管的代码：newbot.py。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import stat
import tempfile
from pathlib import Path

import pytest
import yaml
from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import tier
from test_newbot import FINGERPRINT, Configs, write_configs

from javmem.application.operations.newbot import note_pending
from javmem.interfaces.commands.cli import main

ZONES = ("business", "finance", "garden", "harbor")
MARKS = ("money", "health")
DISPLAY = {"business": "Desk Helper", "finance": "Coin Keeper", "garden": "Garden Keeper", "harbor": "Dock Hand"}
KINDS = ("narrow", "wide", "marked", "star", "test", "none")  # 和区同名的身份是什么样
GENERAL = "general"


def flow(items: list[str] | tuple[str, ...]) -> str:
    return "[" + ", ".join(items) + "]"


@st.composite
def setups(draw: st.DrawFn) -> dict:
    """一份现有配置：{zone: {"sources": {编号: (能带的, 整包打的)}, "identity": 哪一种}}，加上没来源、留着的区。"""
    zones = draw(st.lists(st.sampled_from(ZONES), min_size=1, max_size=4, unique=True))
    world: dict = {}
    for zone in zones:
        sources = {}
        for suffix in ("a", "b")[: draw(st.integers(0, 2))]:
            stamps = draw(st.lists(st.sampled_from(MARKS), unique=True, max_size=1))
            carries = sorted(set(stamps) | set(draw(st.lists(st.sampled_from(MARKS), unique=True))))
            sources[f"{zone}-{suffix}"] = (carries, stamps)
        world[zone] = {"sources": sources, "identity": draw(st.sampled_from(KINDS))}
    if not any(world[zone]["sources"] for zone in zones):  # 至少一条来源：Bot 名单、转换规则不是空的
        world[zones[0]]["sources"][f"{zones[0]}-a"] = ([], [])
    return world


def identity_fields(zone: str, kind: str, zones: list[str]) -> tuple[str, str, str] | None:
    """(env, partitions, sensitive) 的 YAML 写法；没有这个身份的是 None。"""
    other = next((one for one in zones if one != zone), "business")
    return {"narrow": ("prod", flow([zone, GENERAL]), "[]"), "wide": ("prod", flow([zone, GENERAL, other]), "[]"),
            "marked": ("prod", flow([zone, GENERAL]), flow(list(MARKS))), "star": ("prod", '"*"', '"*"'),
            "test": ("test", flow([zone, GENERAL]), "[]"), "none": None}[kind]


def texts(world: dict) -> dict[str, str]:
    """四份配置的原文（照 test_newbot 那几份的写法）。"""
    zones = sorted(world)
    sources = [f"domains: {flow([*zones, GENERAL])}  # 区", "sources:"]
    access = ["identities:", "  desk:            # 日常", "    env: prod", f"    partitions: [{zones[0]}, general]", "    sensitive: []"]
    lexicon = ["format: javmem-lexicon/2", "aliases: []", "bots:"]
    convert = ["rules:"]
    for zone in zones:
        for source, (carries, stamps) in world[zone]["sources"].items():
            sources += [f"  {source}:", f"    note: 编的 {source}", "    framework: demo-chat", "    env: prod", "    channel: chat",
                        f"    default_domain: [{zone}]", f"    may_carry: {flow(carries)}"]
            convert += [f"- match: ^{source}-", f"  source: {source}", "  framework: demo-chat", "  domain:", f"  - {zone}",
                        f"  sensitive: {flow(stamps)}"]
        if world[zone]["sources"]:
            names = ", ".join(f'"{name}"' for name in [*world[zone]["sources"], DISPLAY[zone]])
            lexicon.append(f'  - names: [{names}]')
            lexicon.append(f'    plain: ["{DISPLAY[zone]}"]')
        fields = identity_fields(zone, world[zone]["identity"], zones)
        if fields is not None:
            access += [f"  {zone}:", f"    env: {fields[0]}", f"    partitions: {fields[1]}", f"    sensitive: {fields[2]}"]
    if len(lexicon) == 3:
        lexicon[-1] = "bots: []"
    lexicon += ["not_entities:", "  names: []"]
    convert.append("system_speaker: 系统")
    if len(convert) == 2:
        convert[0] = "rules: []"
    return {name: "\n".join(lines) + "\n" for name, lines in
            (("sources", sources), ("access", access), ("lexicon", lexicon), ("convert", convert))}


@contextlib.contextmanager
def configured(world: dict):  # noqa: ANN201
    """一个临时目录：四份配置、主人的名字、数据目录，环境变量指过去；出来以后还原。"""
    root = Path(tempfile.mkdtemp(prefix="nb"))
    with pytest.MonkeyPatch.context() as patch:
        for name in list(os.environ):
            if name.startswith("JAVMEM_"):
                patch.delenv(name)
        data = root / "data"
        data.mkdir()
        patch.setenv("JAVMEM_DATA_DIR", str(data))
        patch.setenv("JAVMEM_TIMEZONE", "+08:00")
        yield write_configs(root, patch, data, **texts(world))


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = main(list(argv))
    return code, out.getvalue()


def loaded(configs: Configs) -> dict:
    return {"sources": yaml.safe_load(configs.sources.read_text(encoding="utf-8")),
            "access": yaml.safe_load(configs.access.read_text(encoding="utf-8")),
            "convert": yaml.safe_load(configs.convert.read_text(encoding="utf-8"))}


def owner_of(convert: dict, packet_id: str) -> str | None:
    """包号照转换配置认给哪一条来源：头一条对上的规则。"""
    return next((rule["source"] for rule in convert.get("rules") or [] if re.search(rule["match"], packet_id)), None)


STREAMS = ("kite-club-a", "harbor-x", "garden-a-new", "finance-b", "off-bot", "business-a")
BOTS = ("Kite Club", "Harbor Folk", "Garden Keeper", "Coin Keeper", "Off", "Dock Hand", "Ki'te ‘Club’")


@st.composite
def cases(draw: st.DrawFn) -> tuple[dict, list[str]]:
    """一份现有配置，加上 sources add 的参数（不带 --yes）。"""
    world = draw(setups())
    argv = [draw(st.sampled_from(STREAMS)), "--bot", draw(st.sampled_from(BOTS)), "--framework", "demo-chat"]
    if draw(st.booleans()):
        argv += ["--zone", draw(st.sampled_from((*ZONES, "open-air", GENERAL)))]
    known = sorted(source for zone in world for source in world[zone]["sources"])
    if draw(st.integers(0, 3)) == 0:
        argv += ["--same-as", draw(st.sampled_from(known))]
    return world, argv


def problems_after_adding(before: dict, after: dict, argv: list[str], said: str) -> list[str]:
    found = []
    old_ids, new_ids = before["access"]["identities"] or {}, after["access"]["identities"] or {}
    found += [f"原来的身份 {name} 变了：{fields} → {new_ids.get(name)}" for name, fields in old_ids.items() if new_ids.get(name) != fields]
    added = set(after["sources"]["sources"]) - set(before["sources"]["sources"])
    if len(added) != 1:
        return [*found, f"新登记的来源该正好一条：{sorted(added)}"]
    [source] = added
    entry = after["sources"]["sources"][source]
    [zone] = entry["default_domain"]
    if zone == GENERAL or entry.get("env") != "prod" or zone not in after["sources"]["domains"]:
        found.append(f"新来源 {source}：{entry}，区名单 {after['sources']['domains']}")
    rule = next((one for one in after["convert"].get("rules") or [] if one["source"] == source), None)
    stamps = set(rule["sensitive"]) if rule else set()
    old_rules = [one for one in before["convert"].get("rules") or [] if zone in one["domain"]]
    if rule and not {mark for one in old_rules for mark in one["sensitive"]} <= stamps:
        found.append(f"新规则整包打 {sorted(stamps)}，比区 {zone} 原来的规则少")
    old_carries = {mark for one in before["sources"]["sources"].values() if zone in one["default_domain"] for mark in one["may_carry"]}
    if not old_carries <= set(entry["may_carry"]):
        found.append(f"新来源能带 {entry['may_carry']}，比区 {zone} 原来的来源少（{sorted(old_carries)}）")
    used = new_ids.get(zone)
    if not isinstance(used, dict):
        return [*found, f"新 Bot 该用和区同名的身份 {zone}，身份配置里没有"]
    partitions, sensitive = used.get("partitions"), used.get("sensitive")
    if not (partitions == "*" or zone in partitions) or not (sensitive == "*" or stamps <= set(sensitive)):
        found.append(f"新 Bot 的身份 {zone} 看不到自己的包：{used}，新规则整包打 {sorted(stamps)}")
    if "--same-as" not in argv and not (used.get("env") == "prod" and isinstance(partitions, list)
                                        and set(partitions) <= {zone, GENERAL} and sensitive == []):
        found.append(f"没写 --same-as，新 Bot 用的身份 {zone} 却看得宽：{used}")
    for old in sorted(set(before["sources"]["sources"])):
        packet = f"{old}-2031-03-07_2330"
        if rule and owner_of(after["convert"], packet) != owner_of(before["convert"], packet):
            found.append(f"原来的流 {old} 的包 {packet} 改认给 {owner_of(after['convert'], packet)} 了")
    if rule and owner_of(after["convert"], f"{argv[0]}-2031-03-07_2330") != source:
        found.append(f"新流 {argv[0]} 的包认给 {owner_of(after['convert'], argv[0] + '-2031-03-07_2330')}，不是 {source}")
    return found


# 3a70149：区名撞上一个看得宽的同名身份，--zone 明说了也不借（没写 --same-as）
WIDE_NAMESAKE = ({"business": {"sources": {"business-a": ([], [])}, "identity": "narrow"}, "garden": {"sources": {}, "identity": "wide"}},
                 ["kite-club-a", "--bot", "Garden", "--framework", "demo-chat", "--zone", "garden"])


@tier(ci=40)
@given(case=cases())
@example(case=WIDE_NAMESAKE)
def test_a_the_drafted_config_is_never_wider_than_its_zone(case: tuple[dict, list[str]]) -> None:
    world, argv = case
    with configured(world) as configs:
        before_bytes, before = configs.snapshot(), loaded(configs)
        common = ["sources", "add", *argv, "--convert-config", str(configs.convert)]
        code, said = run(*common)
        assert code in (0, 2), f"{argv} 只打出来，退出码 {code}\n{said}"
        found = FINGERPRINT.search(said)
        if code == 0 and found:
            code, said = run(*common, "--yes", "--confirm", found.group(1))
            assert code in (0, 2), f"{argv} 写进去，退出码 {code}\n{said}"
        written = code == 0 and found is not None
        event("写进去了" if written else "没写")
        if not written:
            assert configs.snapshot() == before_bytes, f"{argv} 没写成，配置却变了\n{said}"
            assert not list(configs.sources.parent.glob("*.bak-*")), f"{argv} 没写成，留了拷贝\n{said}"
            return
        problems = problems_after_adding(before, loaded(configs), argv, said)
        assert not problems, f"{argv}\n" + "\n".join(problems) + f"\n{said}"


@pytest.mark.skipif(os.name != "nt", reason="靠只读的文件换不掉来摆；别的系统上只读的照样换得掉")
@tier(ci=6)
@given(victim=st.sampled_from(("sources", "access", "lexicon", "convert")),
       stream=st.sampled_from(("kite-club-a", "harbor-x")), bot=st.sampled_from(("Kite Club", "Harbor Folk")))
def test_b_a_file_that_cannot_be_replaced_leaves_every_file_as_it_was(victim: str, stream: str, bot: str) -> None:
    world = {"business": {"sources": {"business-a": ([], [])}, "identity": "narrow"}}
    with configured(world) as configs:
        common = ["sources", "add", stream, "--bot", bot, "--framework", "demo-chat", "--convert-config", str(configs.convert)]
        code, said = run(*common)
        assert code == 0, said
        before = configs.snapshot()
        path = getattr(configs, victim)
        os.chmod(path, stat.S_IREAD)
        try:
            code, said = run(*common, "--yes", "--confirm", FINGERPRINT.search(said).group(1))
        finally:
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        assert code == 2, f"{victim} 换不上，退出码 {code}\n{said}"
        assert configs.snapshot() == before, f"{victim} 换不上，别的几份却变了\n{said}"


# ---------- c：拼出来的命令 ----------

PS_QUOTES = "'‘’‚‛"  # PowerShell 当单引号的五个字


def ps_single_quoted(text: str) -> tuple[str, str]:
    """text 从一个单引号开头：照 PowerShell 读这个单引号字符串，回（读出来的值，后面剩下的）。"""
    assert text[:1] in PS_QUOTES, text
    value, index = [], 1
    while index < len(text):
        char = text[index]
        if char in PS_QUOTES:
            if index + 1 < len(text) and text[index + 1] in PS_QUOTES:
                value.append(text[index + 1])
                index += 2
                continue
            return "".join(value), text[index + 1:]
        value.append(char)
        index += 1
    raise AssertionError(f"单引号没有收尾：{text}")


def reported(found: object) -> list[dict]:
    """巡检 --json 打出来的每一条（带 kind、message 的）。"""
    if isinstance(found, dict):
        return ([found] if "kind" in found and "message" in found else []) + [one for value in found.values() for one in reported(value)]
    if isinstance(found, list):
        return [one for value in found for one in reported(value)]
    return []


@tier(ci=30)
@given(name=st.text(alphabet=st.sampled_from([*PS_QUOTES, ";", " ", "$", "`", '"', "&", "|", "a", "B", "园", "(", ")"]), min_size=1,
                    max_size=12).filter(lambda name: name.strip() == name and name.strip()))
@example(name="Ki‘te’ Club")  # c52b5c5：弯引号没转义
@example(name="a'; Remove-Item x; '")  # 3a70149：名字拼进命令
def test_c_the_suggested_command_reads_back_the_bot_name(name: str) -> None:
    world = {"business": {"sources": {"business-a": ([], [])}, "identity": "narrow"}}
    with configured(world) as configs:
        # 小帮手记一条（仓库外的小帮手就是这样记的，见开发说明“新 Bot”一节）
        note_pending(configs.data / "logs", "kite-club-a", framework="demo-chat", waiting=2, bot=name, convert_config="Q:/编的/转换.yaml")
        code, said = run("patrol", "--json")
        assert code in (0, 1), said
        [message] = [item["message"] for item in reported(json.loads(said)) if item["kind"] == "source_pending"]
        marker = "javmem sources add kite-club-a --bot "
        assert marker in message, f"巡检没让人跑 sources add：{message}"
        read, rest = ps_single_quoted(message.split(marker, 1)[1])
        assert read == name, f"名字 {name!r}，命令里照 PowerShell 读回来是 {read!r}：{message}"
        assert rest.startswith(" --convert-config "), f"名字后面紧跟着的不对：{rest[:60]!r}"
