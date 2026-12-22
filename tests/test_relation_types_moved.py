"""关系的种类挪到 javmem.domain.extraction.schema（H3.23 第四段）：老的 import 照旧能用、是同一张表；查询接口（MCP）不再载抽取模块。"""

from __future__ import annotations

import subprocess
import sys


def test_the_old_import_still_works_and_is_the_same_table() -> None:
    from javmem.application.extraction import extract
    from javmem.application.extraction.extract import D13_RELATION_TYPES, RELATION_TYPES
    from javmem.domain.extraction import schema as relation_types

    assert RELATION_TYPES is relation_types.RELATION_TYPES and D13_RELATION_TYPES is relation_types.D13_RELATION_TYPES
    assert RELATION_TYPES == ("持有", "托管于", "负责", "任职于", "客户是", "亲属", "隶属于")
    assert extract.SCHEMA_V5 == extract._schema(RELATION_TYPES) and extract.SCHEMA == extract._schema(D13_RELATION_TYPES)


def test_the_mcp_server_loads_without_the_extraction_module() -> None:
    """Wake 的连接器转工具调用时只载 javmem.interfaces.query.mcp：它不该把抽取模块拉进来（那一串要 0.2 秒）。另起一个程序看。"""
    code = "import sys, javmem.interfaces.query.mcp; print('javmem.application.extraction.extract' in sys.modules)"
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, timeout=120, check=True)
    assert done.stdout.strip() == "False"
