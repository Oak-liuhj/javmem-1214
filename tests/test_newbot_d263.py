"""新 Bot（javmem.application.operations.newbot）部署复审剩下的低的，定了改的三处（D263、D284 ③）：每一条先在没改的代码上看它红，再改。

1. 换回原样倒着换，哪一份换不回去就停：剩下的是写的先后里的一截前缀，照样读得通。原来一份不行接着换下一份，剩下的
   可能正好是“来源登记了、Bot 名单里没有”那种读不通的组合；内容本来就是原样的（没换上的）不用换。
2. “拟好以后被改过”留好拷贝、换上以前再核一遍：在临时目录里读一遍的那几秒里别人改了的，不悄悄盖掉。
6. 只打出来的那一遍也先在临时目录里读一遍：读不通的不给指纹、说清楚（m32 第 11 条是同一处）。

登记表、身份、别名表、转换配置、Bot 的名字都是编的。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_newbot import FINGERPRINT, Configs, add, write_configs
from test_newbot_review import _draft

from javmem.application.extraction.write import writer_options
from javmem.application.operations import newbot
from javmem.shared.runtime.config import ConfigError

EDIT = "# 别人这时候加的一行\n".encode("utf-8")


@pytest.fixture
def configs(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir)


def test_1_a_failed_restore_stops_there_and_what_is_left_reads(configs: Configs, monkeypatch: pytest.MonkeyPatch) -> None:
    """写到转换配置出错，往回换时来源登记表换不上：停在那里，前面的别名表、身份不往回换，剩下的照样读得通。"""
    before = configs.snapshot()
    draft = _draft(configs)
    real = newbot._replace_bytes

    def flaky(path: Path, data: bytes) -> None:
        if path == configs.convert and data != before[path]:
            raise OSError("编的：写不进去")
        if path == configs.sources and data == before[path]:
            raise PermissionError("编的：被占着")
        real(path, data)

    monkeypatch.setattr(newbot, "_replace_bytes", flaky)
    with pytest.raises(ConfigError) as caught:
        newbot.apply_draft(draft, configs.settings(), "20310307-091500")
    message = str(caught.value)
    assert "sources.yaml（PermissionError" in message and "没换回去" in message
    assert "lexicon.yaml" in message and "access.yaml" in message and "拷贝" in message
    assert [path.name for path in configs.files() if path.read_bytes() == before[path]] == ["convert-1.2.yaml"]
    writer_options(configs.settings())  # 别名表、身份、来源登记表都是新的：读得通，不报“不在 Bot 名单里”


def test_1_files_that_never_changed_are_not_put_back(configs: Configs, monkeypatch: pytest.MonkeyPatch) -> None:
    """写第一份就出错：只有它可能动过，别的几份一份都不碰（原来四份都往回换一遍）。"""
    before = configs.snapshot()
    draft = _draft(configs)
    real = newbot._replace_bytes
    touched: list[str] = []

    def first_fails(path: Path, data: bytes) -> None:
        touched.append(path.name)
        if path == configs.lexicon and data != before[path]:
            raise OSError("编的：写不进去")
        real(path, data)

    monkeypatch.setattr(newbot, "_replace_bytes", first_fails)
    with pytest.raises(OSError):
        newbot.apply_draft(draft, configs.settings(), "20310307-091500")
    assert touched == ["lexicon.yaml"]
    assert configs.snapshot() == before


def test_2_a_change_during_the_read_through_is_not_overwritten(configs: Configs, monkeypatch: pytest.MonkeyPatch) -> None:
    before = configs.snapshot()
    draft = _draft(configs)
    real_check = newbot._check_before

    def someone_edits(draft: newbot.Draft, settings: object) -> None:
        real_check(draft, settings)  # type: ignore[arg-type]
        with configs.access.open("ab") as handle:
            handle.write(EDIT)

    monkeypatch.setattr(newbot, "_check_before", someone_edits)
    with pytest.raises(ConfigError, match="在拟好以后被改过"):
        newbot.apply_draft(draft, configs.settings(), "20310307-091500")
    assert configs.access.read_bytes() == before[configs.access] + EDIT  # 别人加的那一行还在
    assert all(path.read_bytes() == before[path] for path in configs.files() if path != configs.access)


def test_6_a_draft_that_does_not_read_through_gets_no_fingerprint(configs: Configs,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """同一个 Bot 的第二条流，名字一样、--zone 明说：拟出来的别名表两条 Bot 有同一个写法。原来只打出来时照样给指纹，
    点了头（--yes）才报；现在只打出来时就读一遍，读不通报 2、不给指纹，什么都不写。"""
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    capsys.readouterr()
    before = configs.snapshot()
    code = add(configs, "kite-club-b", "--bot", "Kite Club", "--framework", "demo-chat", "--zone", "kite-club")
    out, err = capsys.readouterr()
    assert code == 2
    assert FINGERPRINT.search(out) is None
    assert "读不通" in err and "同一个写法" in err
    assert configs.snapshot() == before


def test_6_a_draft_that_reads_through_still_gets_its_fingerprint(configs: Configs,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    before = configs.snapshot()
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat") == 0
    assert FINGERPRINT.search(capsys.readouterr().out) is not None
    assert configs.snapshot() == before
