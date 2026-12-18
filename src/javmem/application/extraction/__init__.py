"""按窗口编排预处理、抽取、核验和写账，保留每条说法的原文句子编号和版本。

切窗与合并规则在 domain.extraction，模型和结果库在 infrastructure。
写账子操作归入 writing，由 write.LedgerWriter 统一管理窗口事务。
"""
