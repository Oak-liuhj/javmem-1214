"""从 tests/ 里挪过来的两条（D331，块 1 审阅低 4）：它们借着演练（javmem.evaluation.drill，搬进了额外那一份）核别的东西，放在这里
跟着 tests/extra 的规矩走：没接上额外那一半就整个停下，不是一条一条报 ModuleNotFoundError。
原来在 tests/test_l3_prompt_file.py、tests/test_query_log.py。
"""

from __future__ import annotations

from pathlib import Path

from javmem.application.query import qalog


def test_the_drills_pass_the_prompt_file_on(tmp_path: Path) -> None:
    from javmem.evaluation.drill import common, poison

    base = {"JAVMEM_L3_PROMPT_FILE": str(tmp_path / "候选.md"), "JAVMEM_LLM_API_KEY": "sk-not-real"}
    env = common.drill_env(base, data=tmp_path / "data", token_ledger=tmp_path / "t.csv")
    assert env["JAVMEM_L3_PROMPT_FILE"] == base["JAVMEM_L3_PROMPT_FILE"] and "JAVMEM_LLM_API_KEY" not in env
    real = poison.poison_env(base, data=tmp_path / "d", config=tmp_path / "c", ledger=tmp_path / "l.csv", real=True)
    assert real["JAVMEM_L3_PROMPT_FILE"] == base["JAVMEM_L3_PROMPT_FILE"]
    fake = poison.poison_env(base, data=tmp_path / "d", config=tmp_path / "c", ledger=tmp_path / "l.csv", real=False)
    assert "JAVMEM_L3_PROMPT_FILE" not in fake and fake["JAVMEM_L3_PROMPT"] == "l3-v20"  # 假的那一遍照旧钉着 l3-v20


def test_backup_and_the_drill_leave_the_query_log_locks_out(tmp_path: Path) -> None:
    """备份、删除演练拷数据目录时，问答日志旁边的 .lock 不拷（锁文件拷了没用）。日志、那一笔照拷。"""
    from javmem.application.operations import backup
    from javmem.evaluation.drill.common import copy_data_dir

    for name in ("qa.jsonl.lock", "desk-two.jsonl.lock", f"{qalog.INDEX_FILE}.lock"):
        assert backup._is_lock(name) and qalog.is_lock_name(name)
    assert not backup._is_lock("qa.jsonl") and not qalog.is_lock_name(qalog.INDEX_FILE)
    source = tmp_path / "source"
    logs = source / "logs"
    logs.mkdir(parents=True)
    for name in ("qa.jsonl", "qa.jsonl.lock", qalog.INDEX_FILE, f"{qalog.INDEX_FILE}.lock"):
        (logs / name).write_bytes(b"")
    copy_data_dir(source, tmp_path / "copy")
    assert sorted(path.name for path in (tmp_path / "copy" / "logs").iterdir()) == sorted([qalog.INDEX_FILE, "qa.jsonl"])
