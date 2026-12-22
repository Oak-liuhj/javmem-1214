"""主图用例。账本是唯一的事实来源，投影可以整张重建。

project 生成投影，sync 写入并校验，hook 在写账后尝试同步，search 负责查询。
Neo4j 连接、触发器和配置在 infrastructure.graph，内存替身在 evaluation.testing。
"""
