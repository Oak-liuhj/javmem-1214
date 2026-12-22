"""软变化的应用流程。find 查找待判断的说法，judge 校验模型结论并写入本地缓存。

候选规则和决策在 domain.extraction.soft，模型适配在 infrastructure.models.claude。
低置信度或缺乏证据的结论进入待确认队列，模型不能直接操作账本。
"""
