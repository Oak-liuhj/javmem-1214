"""记忆中的实体、关系、时间精度和确定性词表，读写共用。"""

ENTITY_TYPES = ("人", "公司或机构", "项目", "订单或合同", "地点", "资产")
PRECISIONS = ("minute", "day", "month", "quarter", "year", "unknown")
CERTAINTIES = ("stated", "inferred", "vague")
ROLES = ("subject", "object", "mention")
D13_RELATION_TYPES = ("持有", "托管于", "负责", "任职于", "客户是", "亲属")  # 定义卡的六种（D13）：老提示词的输出格式
# 关系清单（D210 加了隶属于：部门、分公司、子公司 → 它所属的那家）。账本里、查询接口、打分都照它：七种都可能有
RELATION_TYPES = (*D13_RELATION_TYPES, "隶属于")
RELATION_STATES = ("生效", "已结束", "暂停")  # 暂停：D101，“先不管”不算结束
RELATION_CERTAINTIES = ("stated", "inferred")  # 含糊的、没定下来的不抽成关系（04 p3：含糊的不进图）
