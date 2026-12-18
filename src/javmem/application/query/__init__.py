"""只读查询用例。部署身份限定可见范围，所有数据源都须遵守同一范围。

tools 只注册并分发工具，execution 处理账本读事务，view 读取可见账本。
search、entity_card、timeline、relation_at 与 raw_search 分别实现五个工具。
graphhook 连接图查询，qalog 记录问答，stdio 协议由 interfaces.query.mcp 处理。
"""
