"""关系的种类：从 javmem.pipeline.extract 挪到这里，一个字没改（H3.23 第四段，第五任 12-14 点的）。

挪过来是为了查询那一头（javmem.query.mcp：Wake 的连接器转工具调用给常驻查询程序时）不用为了这一张表载整个抽取模块
（它连着载的那一串要 0.2 秒）。`from javmem.pipeline.extract import RELATION_TYPES` 照旧能用：extract 从这里拿。
"""

D13_RELATION_TYPES = ("持有", "托管于", "负责", "任职于", "客户是", "亲属")  # 定义卡的六种（D13）：老提示词的输出格式
# 关系清单（D210 加了隶属于：部门、分公司、子公司 → 它所属的那家）。账本里、查询接口、打分都照它：七种都可能有
RELATION_TYPES = (*D13_RELATION_TYPES, "隶属于")
