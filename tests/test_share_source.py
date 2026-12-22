"""点名共享第 1 步（H3.4）：共享用的来源（来源登记 share: true）只进原文层。

- 登记表认 share: true，写错的几种报配置错误；
- 这种来源的包收进来记成 skipped（和 private 的一样只进原文层），不排队、不送模型抽；
- 原文层照包的区算谁看得到：看通用区的身份查得到，只看自己区的查不到；
- 巡检不因为它报“收进来很久还没进记忆”。

名字、句子都是编的。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from helpers import World, build_packet

from javmem.application.extraction.batch import load_queued, queued_packets
from javmem.application.extraction.write import writer_options
from javmem.application.operations.patrol import run_patrol
from javmem.application.query.raw_search import raw_search
from javmem.domain.intake.sources import load_registry
from javmem.shared.runtime.config import ConfigError, Settings

SOURCES = """\
domains: [business, finance, general]
sources:
  desk-bot:
    framework: demo-chat
    env: prod
    channel: chat
    default_domain: [business]
    may_carry: []
  books-bot:
    framework: demo-chat
    env: prod
    channel: chat
    default_domain: [finance]
    may_carry: [payroll]
  owner-share:
    note: 点名共享
    framework: javmem
    env: prod
    channel: chat
    default_domain: [general]
    may_carry: []
    share: true
"""

ACCESS = """\
identities:
  desk-bot:
    env: prod
    partitions: [business, general]
    sensitive: []
  group-bot:
    env: prod
    partitions: [business]
    sensitive: []
  owner-console:
    env: prod
    partitions: "*"
    sensitive: "*"
"""

SHARE_ID = "2026-12-10_1530_owner-share"
SHARE_PACKET = build_packet(
    source="owner-share",
    packet_id=SHARE_ID,
    framework="javmem",
    kind="adhoc",
    created_at="2026-12-10T15:30:05+08:00",
    covers_from="2026-12-10T15:30:00+08:00",
    covers_to="2026-12-10T15:30:00+08:00",
    domain="[general]",
    body="## 原话 · 15:30\n- [15:30] 我：老周十二月起在示例物流上班。\n",
)
DESK_ID = "2026-12-10_1500_desk-bot"
DESK_PACKET = build_packet(
    stamp="2026-12-10_1500",
    created_at="2026-12-10T15:00:00+08:00",
    covers_from="2026-12-10T14:00:00+08:00",
    covers_to="2026-12-10T15:00:00+08:00",
    body="## 原话 · 14:10\n- [14:10] 我：越南那批订单下周出货。\n",
)


def write_config(tmp_path: Path, sources: str = SOURCES) -> Path:
    path = tmp_path / "sources-share.yaml"
    path.write_text(sources, encoding="utf-8")
    return path


@pytest.fixture
def share_world(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(write_config(tmp_path)))
    access = tmp_path / "access-share.yaml"
    access.write_text(ACCESS, encoding="utf-8")
    monkeypatch.setenv("JAVMEM_ACCESS_FILE", str(access))
    return World(data_dir.resolve(), Settings.from_env())


# ---------- 登记表 ----------


def test_registry_knows_the_share_source(tmp_path: Path) -> None:
    registry = load_registry(write_config(tmp_path))
    share = registry.share_source()
    assert share is not None and share.id == "owner-share" and share.share
    assert not registry.sources["desk-bot"].share
    assert registry.sources["desk-bot"].may_carry == frozenset()


def test_registry_without_share_source(tmp_path: Path) -> None:
    text = SOURCES.split("  owner-share:")[0]
    assert load_registry(write_config(tmp_path, text)).share_source() is None


@pytest.mark.parametrize(
    ("old", "new", "said"),
    [
        ("    share: true\n", '    share: "yes"\n', "share 要写 true 或 false"),
        ("    share: true\n", "    share: 1\n", "share 要写 true 或 false"),
        ("    default_domain: [general]\n    may_carry: []\n    share: true\n",
         "    default_domain: [business]\n    may_carry: []\n    share: true\n", "default_domain 只能写 [general]"),
        ("    default_domain: [general]\n    may_carry: []\n    share: true\n",
         "    default_domain: [general, business]\n    may_carry: []\n    share: true\n", "default_domain 只能写 [general]"),
        ("    default_domain: [general]\n    may_carry: []\n    share: true\n",
         "    default_domain: [general]\n    may_carry: [payroll]\n    share: true\n", "may_carry 要是空的"),
        ("    channel: chat\n    default_domain: [general]\n",
         "    channel: email\n    mailbox: a@example.com\n    default_domain: [general]\n", "channel 要写 chat"),
    ],
)
def test_registry_rejects_bad_share_source(tmp_path: Path, old: str, new: str, said: str) -> None:
    assert old in SOURCES
    with pytest.raises(ConfigError, match=re.escape(said)):
        load_registry(write_config(tmp_path, SOURCES.replace(old, new)))


def test_registry_allows_only_one_share_source(tmp_path: Path) -> None:
    second = "  owner-share-2:\n    env: prod\n    channel: chat\n    default_domain: [general]\n    share: true\n"
    with pytest.raises(ConfigError, match="只能有一条"):
        load_registry(write_config(tmp_path, SOURCES + second))


def test_share_false_is_an_ordinary_source(tmp_path: Path) -> None:
    text = SOURCES.replace("    share: true\n", "    share: false\n")
    registry = load_registry(write_config(tmp_path, text))
    assert registry.share_source() is None


# ---------- 收件：只进原文层 ----------


def test_share_packet_goes_to_raw_layer_only(share_world: World) -> None:
    share_world.drop("inbox/owner-share", SHARE_PACKET)
    share_world.drop("inbox/desk-bot", DESK_PACKET)
    report = share_world.intake()
    assert sorted(outcome.result for outcome in report.outcomes) == ["accepted", "accepted"]

    share = share_world.packet_row(SHARE_ID)
    assert share is not None
    assert (share["state"], share["extraction"], share["queued_at"]) == ("current", "skipped", None)
    assert share["partitions"] == '["general"]'
    desk = share_world.packet_row(DESK_ID)
    assert desk is not None and desk["extraction"] == "queued" and desk["queued_at"] is not None

    sentences = share_world.rows("SELECT text, speaker, speaker_role, origin FROM raw_sentences WHERE packet_id = ?", SHARE_ID)
    assert [(row["text"], row["speaker"], row["speaker_role"], row["origin"]) for row in sentences] == [
        ("老周十二月起在示例物流上班。", "我", "owner", "said")
    ]


def test_extraction_never_picks_the_share_packet(share_world: World) -> None:
    share_world.drop("inbox/owner-share", SHARE_PACKET)
    share_world.drop("inbox/desk-bot", DESK_PACKET)
    share_world.intake()
    batch = load_queued(share_world.settings, "prod")
    assert [packet.packet_id for packet in batch.packets] == [DESK_ID]
    assert batch.problems == [] and batch.context == []
    assert [packet_id for packet_id, _, _ in queued_packets(share_world.settings, "prod")] == [DESK_ID]


def test_raw_layer_follows_the_share_zone(share_world: World) -> None:
    share_world.drop("inbox/owner-share", SHARE_PACKET)
    share_world.intake()
    seen = raw_search({"query": "示例物流"}, settings=share_world.as_caller("desk-bot").settings)
    assert seen["result"] == "hit"
    (item,) = seen["items"]
    assert item["evidence"][0]["source"] == "owner-share"
    assert item["evidence"][0]["speaker_role"] == "owner"
    assert item["scope"] == {"partitions": ["general"], "sensitive": []}
    unseen = raw_search({"query": "示例物流"}, settings=share_world.as_caller("group-bot").settings)
    assert unseen["result"] == "none"


def test_bot_list_check_skips_the_share_source(share_world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """别名表写了 Bot 名单时，出包的对话来源都要在名单里（D92）；共享用的来源不是 Bot，不要求。不然正式库登记了它，
    每一轮写账都报设置不对。"""
    lexicon = tmp_path / "lexicon-share.yaml"
    lexicon.write_text(
        "format: javmem-lexicon/2\naliases: []\nbots:\n  - names: [desk-bot]\n  - names: [books-bot]\n", encoding="utf-8"
    )
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(lexicon))
    options = writer_options(Settings.from_env())
    assert options["lexicon"].bots
    # 真少了一个 Bot 的照样报
    lexicon.write_text("format: javmem-lexicon/2\naliases: []\nbots:\n  - names: [desk-bot]\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="books-bot"):
        writer_options(Settings.from_env())


def test_patrol_does_not_count_share_packets_as_waiting(share_world: World) -> None:
    share_world.drop("inbox/owner-share", SHARE_PACKET)
    share_world.intake()
    items = run_patrol(share_world.settings)
    assert not [item for item in items if item.packet_id == SHARE_ID]
