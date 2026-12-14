"""事实处理线：L1 规整、L2 切窗、L3 抽取。L4 起在后面的小步。

原文不动。每一层的结果都能按原文句子编号（javmem.raw 切出来的，和原文索引一样）追回原文。
"""

from javmem import extend

extend(__path__, __name__)  # 额外那一份里的 javmem/pipeline（邮件那一半……，D314 ③）接在后面；没接上就什么都不做
