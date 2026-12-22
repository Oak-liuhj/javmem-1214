"""新 Bot（javmem.application.operations.newbot）审阅提的几条：每一条先在没修的代码上看它红，再修。

S1 区名和已有的身份同名；M1 巡检那一行少了转换配置、登记了却没规则的不再报；M2 同名区认得太松；M3 Bot 名单那条路进了
general；M4 转换规则的前缀撞了；M5 写进去那一步中途出错；L1 点头点的不是看过的那一份；L2 设置没配齐只写一半；L3 写好了
却报 2；L4 单子的几处小毛病；L5 巡检拼出来的命令；L6 写法上的几处；L7 换上去的配置丢了原来的权限。

登记表、身份、别名表、转换配置、Bot 的名字都是编的。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from test_newbot import ACCESS, CONVERT, FINGERPRINT, LEXICON, SOURCES, Configs, add, run_cli, write_configs

from javmem.application.intake.convert12 import load_convert_config
from javmem.application.operations import newbot
from javmem.application.operations.patrol import patrol_report
from javmem.domain.intake.sources import load_registry
from javmem.domain.language.lexicon import load_lexicon
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError


@pytest.fixture
def configs(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir)


def pending(configs: Configs, stream: str, **fields: object) -> None:
    newbot.note_pending(configs.data / "logs", stream, **fields)  # type: ignore[arg-type]


# ---------- S1 区名和已有的身份同名 ----------


def test_s1_a_new_zone_named_like_an_existing_identity_is_refused(tmp_path: Path, data_dir: Path,
                                                                  monkeypatch: pytest.MonkeyPatch,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    wide = ACCESS + "\n".join(["  owner-console:", "    env: prod", '    partitions: "*"', '    sensitive: "*"', ""])
    configs = write_configs(tmp_path, monkeypatch, data_dir, access=wide)
    before = configs.snapshot()
    assert add(configs, "console-a", "--bot", "Owner Console", "--framework", "demo-chat", "--yes") == 2
    err = capsys.readouterr().err
    assert "身份配置里已经有 owner-console 这个身份" in err and "看全部的区" in err and "撞名" in err
    assert configs.snapshot() == before


def test_s1_a_wide_identity_is_not_lent_to_a_new_bot(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    sources = SOURCES.replace("domains: [business, finance, garden, general]",
                              "domains: [business, finance, garden, toolshed, general]")
    access = ACCESS + "\n".join(["  toolshed:", "    env: prod", "    partitions: [toolshed, business, general]",
                                 "    sensitive: [payroll]", ""])
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=sources, access=access)
    before = configs.snapshot()
    # 区 toolshed 登记表里看着是空的，同名的身份却看得宽：--zone 明说了也不借
    assert add(configs, "toolshed-bot", "--bot", "Toolshed", "--framework", "demo-chat", "--zone", "toolshed", "--yes") == 2
    err = capsys.readouterr().err
    assert "身份 toolshed 能看的不止 toolshed 和 general" in err and "business" in err and "payroll" in err
    assert configs.snapshot() == before


def test_s1_the_same_bot_keeps_its_identity_and_says_what_it_sees(configs: Configs,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat") == 0
    said = capsys.readouterr().out
    assert "新 Bot 用的身份（JAVMEM_CALLER）：garden（已经有，不动），它能看：garden、general，不带敏感标记" in said


def test_s1_the_identity_must_see_the_zone(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    access = ACCESS.replace("partitions: [garden, general]", "partitions: [business, general]")
    configs = write_configs(tmp_path, monkeypatch, data_dir, access=access)
    before = configs.snapshot()
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat", "--yes") == 2
    assert "garden 这个身份看不到区 garden" in capsys.readouterr().err
    assert configs.snapshot() == before


# ---------- M1 转换配置 ----------


def test_m1_the_patrol_line_carries_the_convert_config(configs: Configs) -> None:
    pending(configs, "kite-club-a", framework="demo-chat", bot="Kite Club", convert_config=str(configs.convert))
    [item] = [item for item in patrol_report(configs.settings()).items if item.kind == "source_pending"]
    assert f"--convert-config '{configs.convert}'" in item.message


def test_m1_a_listed_stream_needs_a_convert_config(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    pending(configs, "kite-club-a", framework="demo-chat", bot="Kite Club")  # 小帮手记的，没记转换配置
    before = configs.snapshot()
    assert run_cli(["sources", "add", "kite-club-a", "--yes"]) == 2
    assert "--convert-config" in capsys.readouterr().err and configs.snapshot() == before
    assert run_cli(["sources", "add", "kite-club-a", "--no-convert", "--yes"]) == 0  # 明说不用转的照办
    said = capsys.readouterr().out
    assert "不加转换规则" in said and "下一轮小帮手就开始转" not in said


def test_m1_the_convert_config_on_the_list_is_used(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    pending(configs, "kite-club-a", framework="demo-chat", bot="Kite Club", convert_config=str(configs.convert))
    assert run_cli(["sources", "add", "kite-club-a", "--yes"]) == 0
    registry = load_registry(configs.sources)
    assert load_convert_config(configs.convert, registry).rules[-1].source == "kite-club-a"


def test_m1_registered_without_a_rule_keeps_being_reported(configs: Configs) -> None:
    pending(configs, "desk-bot", framework="demo-chat", waiting=7)
    [item] = [item for item in patrol_report(configs.settings()).items if item.kind == "source_pending"]
    assert item.source == "desk-bot" and "登记了，可转换配置里还没有对得上它的规则" in item.message


# ---------- M2 同名区 ----------


@pytest.mark.parametrize("name", ["小K助手", "K哥", "助手2号", "A总助理", "Ox"])
def test_m2_names_that_do_not_spell_a_zone_are_refused(configs: Configs, capsys: pytest.CaptureFixture[str],
                                                       name: str) -> None:
    assert add(configs, "odd-bot", "--bot", name, "--framework", "demo-chat") == 2
    assert "拼不出区名" in capsys.readouterr().err


def test_m2_plain_words_on_the_bot_list_do_not_make_two_bots_one(configs: Configs,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    # Keeper 在 plain 里：不认成那一个 Bot，照名字开新区、新加一条。可新加的这一条和那一条有同一个写法，写不进去：D263 第 6 条
    # 以后只打出来时就在临时目录里读一遍，报 2、不给指纹（原来给了指纹，点了头才报）
    assert add(configs, "keeper-x", "--bot", "Keeper", "--framework", "demo-chat") == 2
    said, err = capsys.readouterr()
    assert "区：keeper，新区" in said and "Bot 名单新加一条" in said
    assert "读不通" in err and "这一份的指纹" not in said


def test_m2_an_existing_zone_needs_zone_even_when_the_registry_shows_nobody(tmp_path: Path, data_dir: Path,
                                                                           monkeypatch: pytest.MonkeyPatch,
                                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """复审：别的来源的包可以照转换规则、照包头进这个区，登记表的 default_domain 里看不出来。照名字碰上已有的区，
    一律要 --zone 明说；区那一行把转换规则里进这个区的来源也列出来。"""
    convert = CONVERT.replace("  domain:\n  - garden\n", "  domain:\n  - finance\n")  # garden-a 的 1.2 包转进 finance
    configs = write_configs(tmp_path, monkeypatch, data_dir, convert=convert)
    before = configs.snapshot()
    assert add(configs, "ledger-x", "--bot", "Finance", "--framework", "demo-chat", "--yes") == 2
    err = capsys.readouterr().err
    assert "区 finance 已经有了" in err and "--zone finance" in err and configs.snapshot() == before
    assert add(configs, "ledger-x", "--bot", "Finance", "--framework", "demo-chat", "--zone", "finance") == 0
    said = capsys.readouterr().out
    assert "转换规则里进这个区的：garden-a" in said and "包头写这个区的包也会进来" in said


def test_m2_the_zone_line_says_who_else_sees_it(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat") == 0
    said = capsys.readouterr().out
    assert "这个区里原来有：garden-a" in said and "能看这个区的身份：garden" in said


# ---------- M3 general ----------


def test_m3_the_bot_list_path_never_lands_in_general(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    sources = SOURCES + ("  notice-bot:\n    note: 编的公告\n    framework: demo-chat\n    env: prod\n    channel: chat\n"
                         "    default_domain: [general]\n    may_carry: []\n")
    lexicon = LEXICON.replace("not_entities:", '  - names: ["notice-bot", "Notice Board"]\nnot_entities:')
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=sources, lexicon=lexicon)
    before = configs.snapshot()
    assert add(configs, "notice-two", "--bot", "Notice Board", "--framework", "demo-chat", "--yes") == 2
    assert "不放进 general" in capsys.readouterr().err and configs.snapshot() == before


# ---------- M4 转换规则的前缀 ----------


def _with_kite(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch, stream: str) -> Configs:
    sources = SOURCES.replace("garden, general]", f"garden, {stream}, general]") + (
        f"  {stream}:\n    note: 编的\n    framework: demo-chat\n    env: prod\n    channel: chat\n"
        f"    default_domain: [{stream}]\n    may_carry: []\n")
    lexicon = LEXICON.replace("not_entities:", f'  - names: ["{stream}"]\nnot_entities:')
    convert = CONVERT.replace("system_speaker:", f"- match: ^{stream}-\n  source: {stream}\n  framework: demo-chat\n"
                                                 f"  domain: [{stream}]\n  sensitive: []\nsystem_speaker:")
    return write_configs(tmp_path, monkeypatch, data_dir, sources=sources, lexicon=lexicon, convert=convert)


def test_m4_a_new_rule_an_old_one_would_shadow_is_refused(tmp_path: Path, data_dir: Path,
                                                          monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    configs = _with_kite(tmp_path, data_dir, monkeypatch, "kite")
    before = configs.snapshot()
    assert add(configs, "kite-club", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 2
    assert "已有的规则 ^kite- 会先对上" in capsys.readouterr().err and configs.snapshot() == before


def test_m4_a_new_rule_that_would_swallow_another_stream_is_refused(tmp_path: Path, data_dir: Path,
                                                                    monkeypatch: pytest.MonkeyPatch,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    configs = _with_kite(tmp_path, data_dir, monkeypatch, "kite-club")
    pending(configs, "kite-mini", framework="demo-chat")
    before = configs.snapshot()
    assert add(configs, "kite", "--bot", "Kite", "--framework", "demo-chat", "--yes") == 2
    err = capsys.readouterr().err
    assert "新规则 ^kite- 会吃掉" in err and "kite-club" in err and "kite-mini" in err and configs.snapshot() == before


# ---------- M5 写进去那一步 ----------


def _draft(configs: Configs, **changes: object) -> newbot.Draft:
    import argparse

    values: dict[str, object] = {"stream": "kite-club-a", "bot": "Kite Club", "zone": None, "source_id": None,
                                 "framework": "demo-chat", "note": None, "convert_config": str(configs.convert),
                                 "no_convert": False, "yes": True, "confirm": None}
    values.update(changes)
    return newbot.make_draft(argparse.Namespace(**values), configs.settings())


def test_m5_an_interrupt_while_writing_puts_everything_back(configs: Configs, monkeypatch: pytest.MonkeyPatch) -> None:
    before = configs.snapshot()
    draft = _draft(configs)
    real = newbot._replace_bytes
    calls: list[Path] = []

    def interrupted(path: Path, data: bytes) -> None:
        calls.append(path)
        if len(calls) == 2:
            raise KeyboardInterrupt
        real(path, data)

    monkeypatch.setattr(newbot, "_replace_bytes", interrupted)
    with pytest.raises(KeyboardInterrupt):
        newbot.apply_draft(draft, configs.settings(), "20310307-091500")
    monkeypatch.setattr(newbot, "_replace_bytes", real)
    assert configs.snapshot() == before


def test_m5_a_failed_restore_stops_and_says_which(configs: Configs, monkeypatch: pytest.MonkeyPatch) -> None:
    """D263 第 1 条改了 M5 (2) 的规矩：原来一份换不回去接着换下一份，现在倒着换、换不回去就停（剩下的读得通）。"""
    before = configs.snapshot()
    draft = _draft(configs)
    real = newbot._replace_bytes
    state = {"written": 0}

    def flaky(path: Path, data: bytes) -> None:
        state["written"] += 1
        if state["written"] == 4:  # 写到最后一份时出错
            raise OSError("编的：写不进去")
        if state["written"] == 5:  # 换回原样时头一份换不上（倒着换：最后一份没换上，不用换，头一份是来源登记表）
            raise PermissionError("编的：被占着")
        real(path, data)

    monkeypatch.setattr(newbot, "_replace_bytes", flaky)
    with pytest.raises(ConfigError) as caught:
        newbot.apply_draft(draft, configs.settings(), "20310307-091500")
    message = str(caught.value)
    assert "没换回去" in message and "拷贝" in message
    restored = [path.name for path in configs.files() if path.read_bytes() == before[path]]
    assert restored == ["convert-1.2.yaml"]  # 停在来源登记表：前面的别名表、身份不往回换


def test_m5_the_lexicon_is_written_first_and_the_convert_config_last(configs: Configs,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    draft = _draft(configs)
    real = newbot._replace_bytes
    order: list[str] = []

    def record(path: Path, data: bytes) -> None:
        order.append(path.name)
        real(path, data)

    monkeypatch.setattr(newbot, "_replace_bytes", record)
    newbot.apply_draft(draft, configs.settings(), "20310307-091500")
    assert order == ["lexicon.yaml", "access.yaml", "sources.yaml", "convert-1.2.yaml"]


# ---------- L1 点头点的是看过的那一份 ----------


def test_l1_yes_needs_the_fingerprint_of_what_was_shown(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["sources", "add", "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat",
            "--convert-config", str(configs.convert)]
    assert main(argv) == 0
    fingerprint = FINGERPRINT.search(capsys.readouterr().out).group(1)
    before = configs.snapshot()
    assert main([*argv, "--yes"]) == 2 and "--confirm" in capsys.readouterr().err
    assert main([*argv, "--yes", "--confirm", "0123456789"]) == 2 and "对不上" in capsys.readouterr().err
    configs.access.write_text(ACCESS + "\n", encoding="utf-8")  # 看过以后配置变了：指纹跟着变
    assert main([*argv, "--yes", "--confirm", fingerprint]) == 2 and "对不上" in capsys.readouterr().err
    configs.access.write_bytes(before[configs.access])
    assert main([*argv, "--yes", "--confirm", fingerprint]) == 0


# ---------- L2 设置没配齐 ----------


@pytest.mark.parametrize("missing", ["JAVMEM_LEXICON_FILE", "JAVMEM_ACCESS_FILE"])
def test_l2_yes_refuses_when_a_config_is_not_set(configs: Configs, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str], missing: str) -> None:
    monkeypatch.delenv(missing)
    before = configs.snapshot()
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat") == 0
    assert "没配" in capsys.readouterr().out
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 2
    assert "没配" in capsys.readouterr().err and configs.snapshot() == before


# ---------- L3 写好了以后划单子出错 ----------


def test_l3_a_list_update_failing_after_writing_is_only_a_warning(configs: Configs, monkeypatch: pytest.MonkeyPatch,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    pending(configs, "kite-club-a", framework="demo-chat", bot="Kite Club", convert_config=str(configs.convert))

    def broken(*_: object) -> bool:
        raise PermissionError("编的：单子被占着")

    monkeypatch.setattr(newbot, "drop_pending", broken)
    assert run_cli(["sources", "add", "kite-club-a", "--yes"]) == 0
    said = capsys.readouterr().out
    assert "写好了" in said and "单子上那一条没划掉" in said
    assert "kite-club-a" in load_registry(configs.sources).sources


# ---------- L4 单子 ----------


def test_l4_the_list_reads_a_bom_and_survives_deep_json(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    data = {"format": newbot.PENDING_FORMAT, "streams": [{"stream": "kite-club-a", "waiting": 2}]}
    (logs / newbot.PENDING_FILE).write_bytes(b"\xef\xbb\xbf" + json.dumps(data).encode("utf-8"))
    assert [entry.stream for entry in newbot.read_pending(logs)] == ["kite-club-a"]
    (logs / newbot.PENDING_FILE).write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
    with pytest.raises(newbot.PendingUnreadable):
        newbot.read_pending(logs)
    newbot.note_pending(logs, "kite-club-a")  # 读不了的从空的重记，不崩
    assert [entry.stream for entry in newbot.read_pending(logs)] == ["kite-club-a"]


@pytest.mark.parametrize("fields", [{"stream": ""}, {"stream": "x\ny"}, {"stream": "x", "waiting": -1},
                                    {"stream": "x", "waiting": True}, {"stream": "x", "bot": ""}])
def test_l4_note_pending_refuses_values_it_could_not_read_back(tmp_path: Path, fields: dict) -> None:
    stream = fields.pop("stream")
    with pytest.raises(ValueError):
        newbot.note_pending(tmp_path / "logs", stream, **fields)
    assert not (tmp_path / "logs" / newbot.PENDING_FILE).exists()


# ---------- L5 巡检那一行 ----------


def test_l5_the_patrol_line_is_not_built_from_unsafe_names(configs: Configs) -> None:
    pending(configs, "kite; Write-Output x", framework="demo-chat")
    pending(configs, "kite-safe", framework="demo-chat", bot="Kite $(Write-Output x) 'quoted'")
    pending(configs, "kite-curly", framework="demo-chat", bot="Kite’; Write-Output x #")  # 复审：弯引号也当单引号
    found = {item.source: item.message for item in patrol_report(configs.settings()).items if item.kind == "source_pending"}
    assert "javmem sources add kite;" not in found["kite; Write-Output x"]
    assert "--source-id" in found["kite; Write-Output x"]
    assert "--bot 'Kite $(Write-Output x) ''quoted'''" in found["kite-safe"]
    assert "--bot 'Kite’’; Write-Output x #'" in found["kite-curly"]
    assert newbot._ps_quote("‘’‚‛'") == "'" + "‘‘’’‚‚‛‛''" + "'"


def test_new7_a_vanished_target_gets_the_new_bytes_instead_of_nothing(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """复审新 7：换上时出错、原来那份已经不在了（ReplaceFileW 报 1176 那种），临时文件不删，先放回原处。"""
    target = tmp_path / "access.yaml"
    target.write_bytes(b"old\n")

    def vanish(*_: object) -> None:
        target.unlink()
        raise OSError(1176, "编的：原来那份挪走了、新的没换上")

    if os.name == "nt":
        monkeypatch.setattr(newbot, "_replace_file_windows", vanish)
    else:
        real_replace = os.replace
        calls = {"n": 0}

        def first_vanishes(source: object, destination: object) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                vanish()
            real_replace(source, destination)  # type: ignore[arg-type]

        monkeypatch.setattr(newbot.os, "replace", first_vanishes)
    with pytest.raises(OSError):
        newbot._replace_bytes(target, b"new\n")
    assert target.read_bytes() == b"new\n" and not list(tmp_path.glob(".access.yaml.*.tmp"))


# ---------- L6 写法 ----------


def test_l6_configs_with_a_bom_are_edited_and_keep_it(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configs = write_configs(tmp_path, monkeypatch, data_dir, bom=True)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    for path in configs.files():
        assert path.read_bytes().startswith(b"\xef\xbb\xbf") and path.read_bytes().count(b"\xef\xbb\xbf") == 1
    assert load_convert_config(configs.convert, load_registry(configs.sources)).rules[-1].source == "kite-club-a"


def test_l6_an_empty_identities_block_gets_the_first_one(tmp_path: Path, data_dir: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    configs = write_configs(tmp_path, monkeypatch, data_dir, access="# 编的：还没有身份\nidentities:\n")
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    assert "kite-club:" in configs.access.read_text(encoding="utf-8")


def test_l6_a_comment_under_the_last_entry_stays_with_it(tmp_path: Path, data_dir: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    access = ACCESS + "    # sensitive: [payroll]（编的：注释掉的一行）\n"
    configs = write_configs(tmp_path, monkeypatch, data_dir, access=access)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    lines = configs.access.read_text(encoding="utf-8").splitlines()
    assert lines.index("    # sensitive: [payroll]（编的：注释掉的一行）") < lines.index("  kite-club:  # Kite Club：javmem sources add 加的")


# ---------- L7 换上去的配置留着原来的权限 ----------


@pytest.mark.skipif(os.name != "nt", reason="只在 Windows 上跑：查 DACL")
def test_l7_a_replaced_config_keeps_its_own_acl(configs: Configs) -> None:
    # whoami、icacls 的输出照控制台的代码页写（中文 Windows 上不是 UTF-8）：不照文字解，-X utf8 跑也不挂（m32 低 6）。
    # 账户用 SID（只有 ASCII）给权限，结果拿字节判。
    row = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, check=True).stdout
    sid = row.decode("ascii", "replace").strip().rsplit(",", 1)[-1].strip('"')
    assert sid.startswith("S-1-")
    target = str(configs.access)
    subprocess.run(["icacls", target, "/inheritance:r", "/grant:r", f"*{sid}:(F)"], capture_output=True, check=True)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    shown = subprocess.run(["icacls", target], capture_output=True, check=True).stdout
    assert b"(I)" not in shown  # 还是单独设的，没换成从目录继承来的
    assert "kite-club:" in configs.access.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="POSIX 的权限位")
def test_l7_a_replaced_config_keeps_its_mode(configs: Configs) -> None:
    os.chmod(configs.access, 0o600)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    assert (configs.access.stat().st_mode & 0o777) == 0o600
