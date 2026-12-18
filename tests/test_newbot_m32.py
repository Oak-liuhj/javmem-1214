"""新 Bot（javmem.application.operations.newbot）主会话核 m32 时审出来的：每一条先在没修的代码上看它红，再修。

中等 1：认“同一个 Bot”只拿 Bot 的名字对显示名（流的编号、来源编号不和显示名比），看得宽的身份要 --same-as 明说了才借，
理由那一行写清哪个写法对上了哪一条。
中等 2：进已有的区时，新来源能带、新规则整包打这个区原来的敏感标记；“区”那几行写明原来打着哪些。

登记表、身份、别名表、转换配置、Bot 的名字都是编的。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_newbot import ACCESS, CONVERT, LEXICON, SOURCES, Configs, add, run_cli, write_configs

from javmem.application.intake.convert12 import load_convert_config
from javmem.domain.intake.sources import load_registry
from javmem.domain.language.lexicon import load_lexicon


@pytest.fixture
def configs(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir)


def _lines(*parts: str) -> str:
    return "\n".join([*parts, ""])


WIDE_ACCESS = ACCESS.replace("partitions: [garden, general]\n    sensitive: []", 'partitions: "*"\n    sensitive: "*"')

# 区 vault 原来整包打 ledger-mark（像投资区整包打两个标记那样）
VAULT_SOURCES = SOURCES.replace("garden, general]", "garden, vault, general]") + _lines(
    "  vault-a:", "    note: 编的保险柜", "    framework: demo-chat", "    env: prod", "    channel: chat",
    "    default_domain: [vault]", "    may_carry: [ledger-mark]")
VAULT_ACCESS = ACCESS + _lines("  vault:", "    env: prod", "    partitions: [vault, general]", "    sensitive: [ledger-mark]")
VAULT_LEXICON = LEXICON.replace("not_entities:", '  - names: ["vault-a", "Vault Keeper"]\nnot_entities:')
VAULT_CONVERT = CONVERT.replace("system_speaker:", _lines(
    "- match: ^vault-a-", "  source: vault-a", "  framework: demo-chat", "  domain:", "  - vault",
    "  sensitive:", "  - ledger-mark") + "system_speaker:")


def _vault(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir, sources=VAULT_SOURCES, access=VAULT_ACCESS,
                         lexicon=VAULT_LEXICON, convert=VAULT_CONVERT)


# ---------- 中等 1：认“同一个 Bot” ----------


def test_m1_a_stream_id_is_not_matched_against_display_names(configs: Configs,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    """流 gardenkeeper 去掉空格、不分大小写和显示名 Garden Keeper 一样，Bot 的名字却不相干：不认成同一个 Bot。"""
    # 新加的那一条（gardenkeeper）和 Garden Keeper 那一条有同一个写法，写不进去：D263 第 6 条以后只打出来时就读一遍，报 2、不给指纹
    assert add(configs, "gardenkeeper", "--bot", "Weather Kiosk", "--framework", "demo-chat") == 2
    said, err = capsys.readouterr()
    assert "区：weather-kiosk，新区" in said and "Bot 名单新加一条：gardenkeeper" in said
    assert "读不通" in err and "这一份的指纹" not in said


def test_m1_a_wide_identity_is_not_borrowed_by_name(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    """名字对上了看全部的那个 Bot：不自动借它的身份，报 2，叫人 --same-as 明说；明说了才借，打出来的第二行就醒目地说。"""
    configs = write_configs(tmp_path, monkeypatch, data_dir, access=WIDE_ACCESS)
    before = configs.snapshot()
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat", "--yes") == 2
    err = capsys.readouterr().err
    assert "身份 garden 能看的不止 garden 和 general（它能看：看全部的区，全部敏感标记）" in err
    assert "--same-as garden-a" in err and configs.snapshot() == before

    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat", "--same-as", "garden-a",
               "--yes") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith("注意：新 Bot 将用看得宽的身份 garden（它能看：看全部的区，全部敏感标记）")
    assert "--same-as garden-a" in lines[1]
    assert load_registry(configs.sources).sources["garden-b"].default_domain == ("garden",)
    assert load_lexicon(configs.lexicon).bots[1].names[-1] == "garden-b"  # 并进 garden-a 那一条


def test_m1_same_as_joins_the_entry_even_under_a_new_name(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    """新平台上换了个名字的同一个 Bot：--same-as 明说，进它的区、并进它那一条；身份窄，不用醒目提醒。"""
    assert add(configs, "garden-b", "--bot", "Kite Club", "--framework", "demo-chat", "--same-as", "garden-a", "--yes") == 0
    said = capsys.readouterr().out
    assert "区：garden，已有的区（你说它和已登记的来源 garden-a 是同一个 Bot（--same-as））" in said
    assert "注意：" not in said and "Bot 名单里 garden-a 那一条（同一个 Bot）加上 garden-b" in said
    assert load_lexicon(configs.lexicon).bots[1].names[-1] == "garden-b"


def test_m1_the_reason_says_which_name_matched_which_entry(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(configs, "garden-b", "--bot", "garden keeper", "--framework", "demo-chat") == 0
    said = capsys.readouterr().out
    assert "Bot 的名字 garden keeper 对上了 Bot 名单第 2 条（garden-a 那一条）里的 Garden Keeper" in said


@pytest.mark.parametrize(("extra", "says"), [
    (["--bot", "Garden Keeper", "--same-as", "nobody-here"], "--same-as 要写一条已经登记的来源编号"),
    (["--bot", "Garden Keeper", "--same-as", "garden-a", "--zone", "business"], "--same-as 和 --zone 对不上"),
    (["--bot", "Garden Keeper", "--same-as", "desk-bot"], "--same-as 写的 desk-bot 在第 1 条：对不上"),
    (["--bot", "garden-a"], "Bot 的名字 garden-a 是一条已经登记的来源的编号"),
])
def test_m1_contradictions_are_refused(configs: Configs, capsys: pytest.CaptureFixture[str], extra: list[str],
                                       says: str) -> None:
    before = configs.snapshot()
    assert add(configs, "garden-b", "--framework", "demo-chat", *extra, "--yes") == 2
    assert says in capsys.readouterr().err and configs.snapshot() == before


# ---------- 中等 2：照这个区原来打的标记 ----------


def test_m2_joining_a_marked_zone_carries_its_marks(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    """不照打的话，能看 vault、不带这个标记的身份，原来一个包都看不到，新平台的包却全看得到。"""
    configs = _vault(tmp_path, data_dir, monkeypatch)
    assert add(configs, "vault-b", "--bot", "Vault Keeper", "--framework", "demo-chat", "--same-as", "vault-a", "--yes") == 0
    said = capsys.readouterr().out
    assert "这个区原来的规则整包打：ledger-mark" in said and "这个区原来的来源能带：ledger-mark" in said  # m33 A 分开说
    assert "能带敏感标记 ledger-mark（照这个区原来的）" in said and "整包打 ledger-mark（照这个区原来的规则）" in said
    registry = load_registry(configs.sources)
    assert registry.sources["vault-b"].may_carry == frozenset({"ledger-mark"})
    rule = load_convert_config(configs.convert, registry).rules[-1]
    assert rule.source == "vault-b" and rule.sensitive == ("ledger-mark",)


def test_m2_a_new_format_stream_may_carry_the_zone_marks(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """不用转的新格式包，包头照规矩写了这个区的标记：来源登记要能带，不然收件一律拒收。"""
    configs = _vault(tmp_path, data_dir, monkeypatch)
    assert run_cli(["sources", "add", "vault-b", "--bot", "Vault Keeper", "--framework", "demo-chat", "--no-convert",
                    "--same-as", "vault-a", "--yes"]) == 0
    assert load_registry(configs.sources).sources["vault-b"].may_carry == frozenset({"ledger-mark"})


def test_m2_an_unmarked_zone_says_so_and_a_new_zone_carries_nothing(configs: Configs,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat") == 0
    said = capsys.readouterr().out
    assert "这个区原来的规则不整包打敏感标记" in said and "这个区原来的来源不带敏感标记" in said
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    assert "这个区原来的" not in capsys.readouterr().out  # 新区没有“原来的”
    registry = load_registry(configs.sources)
    assert registry.sources["kite-club-a"].may_carry == frozenset()
    assert load_convert_config(configs.convert, registry).rules[-1].sensitive == ()


# ---------- 中等 3：留好的区 ----------

# 区 pantry、身份 pantry 先留好了，还没有来源；Bot 名单里先有它那一条（只有显示名）
RESERVED_SOURCES = SOURCES.replace("garden, general]", "garden, pantry, general]")
RESERVED_ACCESS = ACCESS + _lines("  pantry:", "    env: prod", "    partitions: [pantry, general]", "    sensitive: []")
RESERVED_LEXICON = LEXICON.replace("not_entities:", '  - names: ["Pantry Desk"]\nnot_entities:')


def _reserved(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch, convert: str = CONVERT) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir, sources=RESERVED_SOURCES, access=RESERVED_ACCESS,
                         lexicon=RESERVED_LEXICON, convert=convert)


def test_m3_a_listed_bot_without_sources_is_asked_for_its_zone(tmp_path: Path, data_dir: Path,
                                                               monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    """Bot 名单认出来了，它却还没有来源：不照名字另开新区、新身份，报 2，列出留好的区。"""
    configs = _reserved(tmp_path, data_dir, monkeypatch)
    before = configs.snapshot()
    assert add(configs, "pantry-a", "--bot", "Pantry Desk", "--framework", "demo-chat", "--yes") == 2
    err = capsys.readouterr().err
    assert "Bot 名单第 3 条" in err and "还没有登记过的来源" in err
    assert "留好的区（有同名的身份、还没有来源）：pantry" in err and "--zone" in err
    assert configs.snapshot() == before

    assert add(configs, "pantry-a", "--bot", "Pantry Desk", "--framework", "demo-chat", "--zone", "pantry", "--yes") == 0
    said = capsys.readouterr().out
    assert "区：pantry，已有的区（你给的；Bot 的名字 Pantry Desk 对上了 Bot 名单第 3 条" in said
    assert "新 Bot 用的身份（JAVMEM_CALLER）：pantry（已经有，不动）" in said
    assert load_lexicon(configs.lexicon).bots[2].names == ("Pantry Desk", "pantry-a")  # 并进它那一条
    assert sorted(load_registry(configs.sources).domains) == ["business", "finance", "garden", "general", "pantry"]


def test_m3_a_new_zone_while_reserved_zones_wait_needs_zone(tmp_path: Path, data_dir: Path,
                                                            monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    configs = _reserved(tmp_path, data_dir, monkeypatch)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat") == 2
    err = capsys.readouterr().err
    assert "照名字拼出来的区 kite-club 是新的" in err and "pantry" in err and "--zone kite-club" in err
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--zone", "kite-club") == 0
    assert "区：kite-club，新区（你给的）" in capsys.readouterr().out


def test_m3_a_zone_a_rule_already_routes_into_is_not_reserved(tmp_path: Path, data_dir: Path,
                                                              monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    """转换规则已经有包进 pantry 的，不算“还没有来源”：照旧照名字开新区。"""
    convert = CONVERT.replace("system_speaker:", _lines(
        "- match: ^pantry-old-", "  source: desk-bot", "  framework: demo-chat", "  domain:", "  - pantry",
        "  sensitive: []") + "system_speaker:")
    configs = _reserved(tmp_path, data_dir, monkeypatch, convert=convert)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat") == 0
    assert "区：kite-club，新区（照名字开的新区）" in capsys.readouterr().out


# ---------- 低 2：有 Bot 名单时，主人的名字也要配 ----------


def test_low2_the_owner_file_counts_when_there_is_a_bot_list(configs: Configs, monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    """没配主人的名字，读一遍时核不了主人的名字和 Bot 名单撞没撞（D62）：写进去以后，按时跑的一轮写账每回报设置不对。"""
    monkeypatch.delenv("JAVMEM_OWNER_FILE")
    before = configs.snapshot()
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat") == 0
    assert "没配主人的名字（JAVMEM_OWNER_FILE）" in capsys.readouterr().out
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 2
    assert "没配主人的名字（JAVMEM_OWNER_FILE）" in capsys.readouterr().err and configs.snapshot() == before


def test_low2_a_bot_named_like_the_owner_is_caught_once_the_owner_file_is_there(configs: Configs,
                                                                                capsys: pytest.CaptureFixture[str]) -> None:
    owner = configs.access.parent / "owner.yaml"
    owner.write_text("names: [Kite Club]\n", encoding="utf-8")  # 编的：Bot 的名字正好是主人的一个名字
    before = configs.snapshot()
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 2
    assert "主人的名字也写在" in capsys.readouterr().err and configs.snapshot() == before
