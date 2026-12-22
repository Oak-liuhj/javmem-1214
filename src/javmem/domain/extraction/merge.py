"""L5 合并和替代：同一事实合并证据，规则判新旧。这里是不碰账本的那一半，写账本的在 javmem.application.extraction.write。

**同一事实：** 可见范围一样（D30：范围不同的不合并，内容相同也各算一条）、主体一样、属性和值一样
（比对写法：NFKC、不分大小写、去掉空白和标点），就是同一条事实，证据合在一起。没有值的，按属性和事实文字比；没有属性的，按
事实文字比。
键是 merge_key，事实编号 F 加它的前 16 位：同样的说法不管哪个窗口、什么先后写进来，都是同一条。

**判新旧：** 可见范围、主体、属性一样，值不一样，算同一件事的新旧说法（group_key）。按每一句算：一条事实最后
一次被说之后，同组别的值第一次被说的那一句替代它，替代的时间就是那一句的说话时间；之后再没有别的值被说的
现行（几条同一时刻说的都现行）。晚到的旧消息自然排在前面，只补历史。说话时间只到分钟：同一个包里同一分钟的两条消息，照小节、
行号分先后（said_after，H3.23 A1）。

- **同一时刻说的不互相替代：** 同一条消息里的（同一句话、同一张表里列出的几档报价）、两个包里同一分钟说的，是并列的。
- **多值的属性不判新旧：** 属性结尾的中心词是偏好、要求、安排、活动、字段、报价、清单这类的，一个主体同时可以有
  好几条，新来的不让旧的失效（MULTI_VALUED）。看 36 个测试包，值不一样的 11 组里，替代错了的都是这几种。
- **比对写法里数的标点留着：** 12.5 和 125、11/2 和 1/12、$100 和 ¥100、-5 和 5 不是同一个值（key_text）。
- **冻结的不自动替代（D12，J2.12 管冻结和待确认）：** 冻结的那条一直现行；比它晚说的同组事实写成待确认
  （pending_reason frozen_conflict），每一对进一次待确认队列。
- **外部内容不替代主人原话（D204）：** 主人自己说过的那条（没冻结），后来外部内容（邮件、[外部:…]、[转发 …]、附件说明，
  J2.13 的转述）说了别的值，不替代它；外部说的那条和冻结的一样待确认（frozen_conflict），主人定了才换。按每一刻算：这一刻
  这条事实的几句全不是说话人自己的话才算外部。主人自己后来说的、Bot 和同事在对话里自己说的照旧替代；外部对外部照旧。
  主人说过以后已经被换掉（别的值有过不是外部的一刻）、只是外部内容又说回来的旧值，不再护着。
- **可见范围不同的不判新旧：** 和不合并一样，一个身份看到的新旧只按它看得到的内容算（query-api 3.2）。

**实体对齐：** 名字（L3 给的最完整的叫法）的比对写法加类型，就是实体编号（E 加前 16 位）；没有同名同类型的
（只在别的可见范围里用着的也算没有：看不到的内容不能把一个人拆成两个，H3.23 A3），
按别名找，只认出处和这个窗口可见范围一样的别名（D30：看不到的内容不能把两个叫法连起来）：只对上一个就是它，
对上好几个就新建一个、进待确认（ambiguous_entity），这个实体当主体的事实写成待确认。名字和原文里的写法都记成别名，
出处是窗口里第一句写着它的话。代词、称呼、泛指（他、我们、对方、客户……）和一个字的名字不建实体、不记别名，
事实的主体是空的；对话里的主人一个库一个实体（L3 叫它“主人”的，以及主人自己说的“我”，见 write._is_owner）。
L3 直接写主人的名字的（D62），名字写在仓库外的配置里（JAVMEM_OWNER_FILE），也挂到主人上。
歧义按可见范围算：别的范围里的歧义不算。

**别名表第二版（J3.6，D100，javmem.domain.language.lexicon）：** 先后是主人 → 泛称和别名表里不建实体的 → 别名表的组 → 上面那几步。
组里的名字（或者拆开以后每一段都是这一组的）、类型对得上（from_types 也算）、窗口的分区都在这一组的 where 里的，
对到“类型加标准名”算出来的编号，实体的标准名就是组里第一个名字：和写的先后无关，整本重建、一包一包地写都一样。
按别名、拆名字找到的候选里，和这个名字记成“不是同一个”（apart）的去掉。没写 format 的第一版照旧只用来找。

规则版本 L5_VERSION。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from javmem.domain.extraction.evidence import fold
from javmem.domain.extraction.normalize import Scope
from javmem.domain.extraction.timeline import DIRECTIVE_PREFIX as DIRECTIVE_PREFIX
from javmem.domain.extraction.timeline import EARLIER as EARLIER
from javmem.domain.extraction.timeline import ENDED as ENDED
from javmem.domain.extraction.timeline import SHELL_PREFIX as SHELL_PREFIX
from javmem.domain.extraction.timeline import Decided as Decided
from javmem.domain.extraction.timeline import Place as Place
from javmem.domain.extraction.timeline import RelationClaimView as RelationClaimView
from javmem.domain.extraction.timeline import RelationSummary as RelationSummary
from javmem.domain.extraction.timeline import Statement as Statement
from javmem.domain.extraction.timeline import TimelineSegment as TimelineSegment
from javmem.domain.extraction.timeline import as_decided as as_decided
from javmem.domain.extraction.timeline import asked_letter as asked_letter
from javmem.domain.extraction.timeline import claim_order as claim_order
from javmem.domain.extraction.timeline import date_bounds as date_bounds
from javmem.domain.extraction.timeline import relation_segments as relation_segments
from javmem.domain.extraction.timeline import relation_timeline as relation_timeline
from javmem.domain.extraction.timeline import said_after as said_after
from javmem.domain.extraction.timeline import said_key as said_key
from javmem.domain.extraction.timeline import state_run as state_run
from javmem.domain.extraction.timeline import summarize_segment as summarize_segment
from javmem.domain.language import numbers as zh_numbers
from javmem.shared.runtime.config import ConfigError
from javmem.shared.runtime.yamlio import load_yaml

BILINGUAL_NAME_PARTS = 2
MIN_CODE_LETTERS = 3
MIN_NAME_CHARS = 2

# v5：附件的正文不算主人说的（文件里的“我”是写文件的人，D72 审阅）
# v6：J2.14 中文规则：名字里写在一起的几个叫法拆开、公司的法律后缀、仓库外的别名表、值的统一写法、Bot 一对一时的“你”
# v7：发件人那一句撤回了（“[已撤回]”）的邮件窗口里，主人的名字不按名字挂到主人上（D73 第 16 条以后的审阅）
# v8：别名表第二版（J3.6，D100）：组里的名字对到标准名算出来的编号（where、from_types），不建实体的名字，
#     按别名找到的候选里去掉“不是同一个”的
# v9：J4.4 关系写进账本（同一条关系合证据、分段），只出现在关系里的“我”也看关系的证据是谁说的
# v10：J4.6 对话里纠正关系（javmem.domain.governance.correct）：纠正掉的结束日子不拿说话那天顶上、记着被纠正，财务投资的先挡住，
#      Bot 当场说错的不记（R05；和纠正给成同一处说它结束了的说法的，Bot 那句不算证据），同一对人纠正成另一种亲属的旧的结束，
#      抽取没抽出来的纠正问主人；没写开始日子又说它结束了的，结束日子写法和已经结束的哪一段一样，归那一段（真调测试题 K25）
# v11：D204 外部内容（邮件、[外部:…]、[转发 …]、附件说明）后来说的不替代主人原话说的，进待确认，主人定了才换
# v12：D210 加了隶属于：同一时间一个、按主体（一个部门同一时间只归一家，新的来了旧的结束）；负责的“代表哪一家”顺着隶属于
#      找到最上面那家（D215，write._top_unit）
# v13（H3.23 第一段，12-12 体检撞出来的）：
#   - 事实：同一分钟里，同一个包的两条消息照小节、行号分先后，后一条替代前一条（succession；以前一分钟算一刻，两个值都现行）
#   - 同一分钟里的几句，小节、行、句按数排，不按编号的字排（sentence_order；以前第 10 行排在第 9 行前面，后说的当成先说的）
#   - 认人：只在别的可见范围里用着的同名实体不算“已经有了”，先照这个范围的别名找（write._used_in；以前看不到的包能把人拆成两个）
#   - 关系：一句话里说甲结束了、在乙的（“从甲转到乙”）是换了；以前哪一处先走照编号的字排，一半的方向当成“A 或 B”去问
#   - 关系的软变化：同一分钟里紧接着说的“可能”也先放着，和事实一样（以前直接换掉）
#   - 负责的代表哪一家：还没定有没有这回事的任职于（判断 C 拿不准的）不算，主人说留了才算；主人说过他在哪家的，只有外部内容说的
#     别家不算（write._employer；以前能把现行的负责顶掉）
#   - 分段：后来补说的、整个早于前面某一段的那几天另起一段，不归进那一段（relation_timeline 的 closed_home；以前后一段的日子没了）
#   - 关系也照 D204：外部内容说的不顶掉、不结束主人亲口说的那一条，写的日子也不拿来压他的话，进待确认；定过的按那句话、说的是哪样
#     东西认（relation_timeline、write._outer_ruling；以前只有事实这样）
#   - 先问他（D322）：主人说过、点过、冻结着的，和外部内容对不上一律先问。Bot、同事又说一遍原来的，不算他答过，照旧问；他点的、答的算在那一刻，
#     那以前谁又说了一遍输的那一边（晚到的也是），压不过他；那以后 Bot、同事又说，也不能自己换回去，先问（否过的不再问）（succession、
#     relation_timeline、as_decided、write._vouched）
# v14（隐式不变量找到的，D342）：
#   - 没有值的事实按属性和事实文字认；同一句话两处抽成不同的属性，以前并成一条，属性跟着说法变，判新旧的组还是头一处的（INV-K-1）。
#     有属性、没有值的那几条编号会变
#   - 关系的时间段不倒着：说好哪天开始、没到那天就换了的，哪天结束的空着（以前写说话那天，INV-7-1）；说好到哪天、又说从更晚的一天
#     开始的，分两段（以前合成一段，INV-7-2）（relation_timeline、summarize_segment）
L5_VERSION = "l5-v14"

# 多值的属性：一个主体同时可以有好几条，新的不替代旧的。看属性结尾的中心词（比对写法）：
# “投资偏好”“活动安排”是多值的，“计划出货日期”“任务负责人”“报价单价”不是
MULTI_VALUED = re.compile(
    r"(?:偏好|喜好|爱好|兴趣|要求|规矩|规则|纪律|习惯|约定|原则|注意事项|注意|提醒|待办|事项|任务|安排|活动|日程|计划|"
    r"字段|栏目|报价|建议|意见|观点|看法|问题|风险|备注|说明|记录|事件|进展|动态|经历|特点|优点|缺点|标签|清单|列表|"
    r"preferences?|requirements?|rules?|notes?|tasks?|todos?|plans?|events?|quotes?|fields?|tags?|lists?)$"
)
# 不记成别名的：代词、称呼、泛指
NOT_ALIASES = frozenset(
    {
        "我",
        "我们",
        "你",
        "您",
        "你们",
        "我自己",
        "你自己",
        "您自己",
        "他",
        "她",
        "它",
        "他们",
        "她们",
        "它们",
        "咱们",
        "大家",
        "自己",
        "本人",
        "对方",
        "主人",
        "用户",
        "客户",
        "老板",
        "领导",
        "同事",
        "朋友",
        "孩子",
        "儿子",
        "女儿",
        "爸爸",
        "妈妈",
        "老公",
        "老婆",
        "这个",
        "那个",
        "这家",
        "那家",
        "这位",
        "那位",
        "该公司",
        "本公司",
        "公司",
        "对方公司",
        "银行",
        "学校",
        "i",
        "me",
        "we",
        "us",
        "you",
        "he",
        "she",
        "it",
        "they",
        "them",
        "client",
        "customer",
        "boss",
        "the company",
    }
)

_KEEP_SYMBOLS = frozenset("%$¥€£₩")


def key_text(text: str | None) -> str:
    """比对写法：fold 以后去掉标点，数里的标点留着。

    两个数字之间的小数点、斜杠、冒号、连字符留着（12.5 和 125、11/2 和 1/12 不一样），千分位的逗号去掉
    （12,500 和 12500 一样）；货币和百分号留着（$100 和 ¥100 不一样）；数前面的负号留着（-5 和 5 不一样）。
    """
    folded = fold(text or "")
    out = []
    for index, char in enumerate(folded):
        if char.isalnum():
            out.append(char)
            continue
        before = folded[index - 1] if index > 0 else ""
        after = folded[index + 1] if index + 1 < len(folded) else ""
        if char in ".,/:-" and before.isdigit() and after.isdigit():
            if char == "," and folded[index + 1 : index + 4].isdigit() and not folded[index + 4 : index + 5].isdigit():
                continue  # 千分位
            out.append(char)
        elif char in _KEEP_SYMBOLS:
            out.append(char)
        elif char in "-+" and after.isdigit() and not before.isdigit():
            out.append(char)
    return "".join(out)


def name_key(name: str) -> str:
    """实体名字、别名的比对写法：NFKC、不分大小写、去掉空白；两头的标点去掉，中间的留着（A+B、3.0）。"""
    folded = fold(name)
    return folded.strip("。，、；：！？.,;:!?…—–-~·()（）[]［］【】「」『』《》〈〉<>\"'")


def usable_alias(text: str) -> bool:
    """能当别名、能按名字对齐的写法：两个字以上，不是代词、称呼、泛指。"""
    key = name_key(text)
    return (
        len(key) >= MIN_NAME_CHARS
        and key not in NOT_ALIASES
        and unicodedata.normalize("NFKC", text).strip().casefold() not in NOT_ALIASES
    )


# ---------- 名字里写在一起的几个叫法（J2.14） ----------

_PAREN = re.compile(r"\(([^()]{1,60})\)")  # NFKC 以后全角括号也是半角的
_SPACES = re.compile(r"\s+")
_SPACED_SLASH = re.compile(r"\s+/\s*|\s*/\s+")  # 两边至少一边有空格的斜杠；KVLT/NRDX 这种连着写的不拆
_TICKER = re.compile(r"[A-Z0-9][A-Z0-9 .\-]{1,14}")  # 证券代码、编号这类：大写字母和数字
_MAX_NAME = 120  # 再长的名字不拆：不是名字，正则也会慢
# 公司的法律后缀（只对“公司或机构”）：岱川实业有限公司、Halvorsen Co. Ltd.。控股、集团、Holdings 不算：
# “岱川控股”和“岱川有限公司”可能是两家
LEGAL_SUFFIX = re.compile(
    r"(?:\s*+(?:股份有限公司|有限责任公司|有限公司|股份公司)|[\s,]++(?:co\.?,?\s*+ltd\.?|company\s++limited|limited|ltd\.?|"
    r"inc\.?|incorporated|corp\.?|corporation|llc|l\.l\.c\.|plc|pte\.?\s*+ltd\.?|pty\.?\s*+ltd\.?|gmbh|ag|s\.a\.|sa|n\.v\.|"
    r"nv|b\.v\.|bv|k\.k\.|kk))+$",
    re.IGNORECASE,
)
# 括号里含这些的，是在说哪一部分、哪一类、什么身份（“Halvorsen（日本）”是日本那家，“NRDX（债券）”的“债券”是品类，
# “赵六（采购经理）”的“采购经理”是职务），不是另一个叫法：整个名字不拆
_QUALIFIER = re.compile(
    r"中国|大陆|内地|香港|澳门|台湾|日本|韩国|美国|英国|法国|德国|瑞士|新加坡|马来西亚|泰国|越南|印度|澳洲|澳大利亚|"
    r"加拿大|欧洲|亚洲|亚太|北美|全球|国际|海外|上海|北京|深圳|广州|杭州|东京|纽约|伦敦|总部|总行|分行|支行|分公司|"
    r"子公司|母公司|办事处|分部|部门|事业部|团队|集团|控股|中国区|大中华区|本地|当地|已注销|已退市|退市|停牌|"
    r"[一二三四五六七八九十\d]+期|份额|累购|累沽|正股|股票|期权|债券|基金|票据|存款|理财|结构性产品|账户|持仓|组合|"
    r"总监|经理|主任|主管|总裁|董事|老板|老师|律师|医生|司机|秘书|助理|房东|阿姨|保姆|会计|顾问|代表|专员|客服|销售|"
    r"财务|同事|朋友|太太|先生|女士|中介|业主|甲方|乙方|房客|租客|物业|供应商|厂家|商家|师傅|家长|学生|护士|翻译|代理|经纪|"
    r"(?a:(?i:\b(?:japan|china|hong kong|singapore|europe|asia|apac|global|international|group|branch|hq|"
    r"common stock|stock|shares|bond|fund|account|ceo|cfo|cto|coo|vp|director|manager|partner|sales|assistant|"
    r"lawyer|driver|boss|pm|hr|rm|bd|ir|gm|md|ae|"
    r"nasdaq|nyse|hkex|sgx|tse|lse|sse|szse|otc|adr|fcn|etf|reit|ipo|usd|hkd|sgd|cny|rmb|jpy|eur|usa|emea|latam)\b))"
)
_NICKNAME = 3  # 人名括号里两边都是中文的，括号里不超过这么多字才当小名（沈禾苗（苗苗））


@dataclass(frozen=True)
class NameParts:
    """名字里拆出来的叫法（merge.name_parts）。

    outer：括号外面那段、去掉法律后缀的、人名斜杠两边的，按别名找实体；inner：括号里的另一个叫法，只按实体自己的名字找
    （别的实体括号里拆出来的别名不算，免得“职务”“地方”这类把不同的人连起来）；codes：括号里的代码（4421 JT），
    是很强的标识，按别名找。三样都记成别名。
    """

    outer: tuple[str, ...] = ()
    inner: tuple[str, ...] = ()
    codes: tuple[str, ...] = ()

    @property
    def every(self) -> list[str]:
        return list(dict.fromkeys([*self.outer, *self.inner, *self.codes]))


def _has_cjk(text: str) -> bool:
    return any(unicodedata.name(char, "").startswith("CJK UNIFIED") for char in text)


def _has_latin(text: str) -> bool:
    return any(char.isascii() and char.isalpha() for char in text)


def _ticker_like(text: str) -> bool:
    """像证券代码、缩写：大写字母和数字，带数字或者至少三个字母（HK、US 这种两个字母的是地方，不算）。"""
    text = text.strip()
    if not _TICKER.fullmatch(text):
        return False
    return any(char.isdigit() for char in text) or sum(char.isalpha() for char in text) >= MIN_CODE_LETTERS


def _code(text: str) -> bool:
    """编号、带数字的代码（4421 JT、6127 HK、XS0000000001）：很强的标识，按别名找。全是字母的缩写（KVLT、FCN、NASDAQ）
    不算：交易所、产品类型的缩写会把不同的东西连起来。"""
    return _ticker_like(text) and any(char.isdigit() for char in text)


def _codes(text: str, test=_code) -> list[str]:
    parts = [part.strip() for part in _SPACED_SLASH.split(text)]
    return parts if all(test(part) for part in parts) else []


def _alternative(outer: str, inner: str, entity_type: str) -> bool:
    """括号里外是不是同一个东西的两种叫法。人：一边中文一边是字母（程一舟（Yizhou）），或者两边都是中文、括号里是
    不超过三个字的小名；别的：一边中文一边不是（Corvalis（松岚）、远帆（6127 HK）），或者一边是代码（KVLT（Kovalt））。
    括号里是地方、分支、品类、职务的不算。"""
    if not outer or not inner or _QUALIFIER.search(inner):
        return False
    if entity_type == "人":
        if _has_cjk(outer) and _has_cjk(inner):
            return not _has_latin(inner) and len(inner) <= _NICKNAME
        return _has_cjk(outer) != _has_cjk(inner)
    return _has_cjk(outer) != _has_cjk(inner) or _ticker_like(outer) or bool(_codes(inner, _ticker_like))


def name_parts(name: str, entity_type: str) -> NameParts:
    """名字里写在一起的几个叫法（J2.14）：括号里外（“Corvalis（松岚）”“Morrow (4421 JT)”）；人名两边带空格的斜杠，
    要一边中文一边是字母（“沈禾苗（苗苗）/ Nora”）；公司或机构去掉法律后缀（“岱川实业有限公司”是“岱川实业”）、
    括号里斜杠隔开的几个代码（“(4421 JT / 4421.T)”）。资产、订单里的斜杠是一篮子，不拆。都是能当别名的写法，
    不含名字本身。"""
    text = unicodedata.normalize("NFKC", name).strip()
    if len(text) > _MAX_NAME:
        return NameParts()
    inners = [match.group(1).strip() for match in _PAREN.finditer(text)]
    outer = _SPACES.sub(" ", _PAREN.sub(" ", text)).strip()
    split = bool(inners) and all(_alternative(outer, inner, entity_type) for inner in inners)
    if not split:
        inners, outer = [], text
    outers = [outer] if split else []
    names: list[str] = []
    codes: list[str] = []
    for inner in inners:
        tickers = _codes(inner, _ticker_like) if entity_type != "人" else []
        if len(tickers) > 1 and entity_type != "公司或机构":
            continue  # 资产、订单的括号里几个代码是一篮子
        strong = _codes(inner) if entity_type != "人" else []
        if strong:
            codes += strong  # 带数字的代码：按别名找
        elif len(tickers) > 1:
            names += tickers  # 公司的几个全是字母的缩写：当括号里的叫法
        else:
            names.append(inner)
    if entity_type == "人":
        pieces = [piece.strip() for piece in _SPACED_SLASH.split(outer)]
        if len(pieces) == BILINGUAL_NAME_PARTS and _has_cjk(pieces[0]) != _has_cjk(pieces[1]):
            outers = pieces
    if entity_type == "公司或机构":
        stripped = LEGAL_SUFFIX.sub("", outer).strip(" ,")
        if stripped != outer:
            outers.append(stripped)
    own = name_key(name)

    def usable(parts: list[str]) -> tuple[str, ...]:
        return tuple(part for part in dict.fromkeys(parts) if part and usable_alias(part) and name_key(part) != own)

    return NameParts(outer=usable(outers), inner=usable(names), codes=usable(codes))


def name_variants(name: str, entity_type: str) -> list[str]:
    """name_parts 拆出来的每一个叫法。"""
    return name_parts(name, entity_type).every


# 对话里的主人（规范第 5 节）：几个包、几个 Bot 说的都是同一个人，一个库一个实体。邮件里的“我”是发件人，不算。
# L3 叫主人的名字（渲染给它的窗口里主人标的是“主人”）不管谁说的都是主人；第一人称要看是谁说的（write._is_owner）
OWNER_NAMES = frozenset({"主人", "记忆主人", "记忆的主人"})
FIRST_PERSON = frozenset({"我", "我自己", "本人"})
# D78：Bot 一对一跟主人说话时的“你”“您”是主人（窗口里只有主人和这一个 Bot 说话时，见 write._is_owner）
SECOND_PERSON = frozenset({"你", "您", "你自己", "您自己"})
OWNER_NAME = "主人"

# D62：主人的名字（中文名、英文名）。L3 有时直接写主人的名字，或者拼在一起写（“中文名 / 英文名”“主人（英文名）”），
# 这些也是主人。名字只写在仓库外的配置里，代码里没有。拼写之间认这些分隔：斜杠、竖线、顿号、逗号、分号、括号
_NAME_PARTS = re.compile(r"[/／|｜、,，;；()（）]")


def load_owner_names(path: Path | None) -> frozenset[str]:
    """主人的名字的比对写法。配置文件是 YAML：names: [中文名, 英文名]。没配是空的，只认“主人”“我”这些叫法。
    写错了报 ConfigError，消息里不带名字。"""
    if path is None:
        return frozenset()
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, RecursionError) as error:
        raise ConfigError(f"主人的名字的配置读不了：{type(error).__name__}") from None
    names = data.get("names") if isinstance(data, dict) else None
    if not isinstance(names, list) or not names or not all(isinstance(name, str) and name_key(name) for name in names):
        raise ConfigError("主人的名字的配置要写成 names: [名字, ……]，每个都不能是空的")
    unknown = set(data) - {"names"}
    if unknown:
        raise ConfigError("主人的名字的配置里有认不出的字段")
    return frozenset(name_key(name) for name in names)


def owner_by_name(name: str, owner_keys: Collection[str]) -> bool:
    """这个名字是不是主人（D62）：就是配置里的一个名字，或者只由配置里的名字和“主人”这些叫法拼成，
    而且至少有一个是配置里的名字。“英文名 的同事”“中文名公司”这种不是。"""
    if not owner_keys:
        return False
    parts = [key for key in (name_key(part) for part in _NAME_PARTS.split(name)) if key]
    allowed = set(owner_keys) | {name_key(label) for label in OWNER_NAMES}
    return bool(parts) and all(part in allowed for part in parts) and any(part in owner_keys for part in parts)


def _sha(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def scope_key(scope: Scope) -> str:
    return json.dumps(scope.as_dict(), ensure_ascii=False, sort_keys=True)


def value_text(value: str | None, said: date | None = None, attribute: str | None = None) -> str:
    """值的比对写法：只是一个金额或一个日期的换成统一的写法（J2.14，javmem.domain.language.numbers.value_key：`5 万` 和 `50000`、
    `USD 384k` 和 `USD 384,000`、`11月18日` 和 `2026-11-18` 是同一个值），别的照 key_text。"""
    if value is None:
        return ""
    return zh_numbers.value_key(value, said, attribute) or key_text(value)


def merge_key(
    scope: Scope,
    subject_id: str | None,
    attribute: str | None,
    value: str | None,
    content: str,
    *,
    said: date | None = None,
) -> str:
    """同一事实的键。said 是说法最早的那一句说话的那天：没写年份的日期取它的那一年。属性一定在键里：判新旧的组（group_key）照
    属性算，同一条事实的几处说法属性得一样。"""
    kind = key_text(attribute)
    if kind and key_text(value):
        return _sha("javmem-fact", scope_key(scope), subject_id or "", kind, value_text(value, said, attribute))
    return _sha("javmem-fact-text", scope_key(scope), subject_id or "", key_text(content), *([kind] if kind else []))


def group_key(scope: Scope, subject_id: str | None, attribute: str | None) -> str | None:
    """判新旧的组。没有主体、没有属性、属性是多值的（看结尾的中心词），没有组。"""
    key = key_text(attribute)
    if not subject_id or not key or MULTI_VALUED.search(key):
        return None
    return _sha("javmem-group", scope_key(scope), subject_id, key)


def fact_id_of(key: str) -> str:
    return "F" + key[:16]


def entity_id_of(entity_type: str, key: str) -> str:
    return "E" + _sha("javmem-entity", entity_type, key)[:16]


def alias_id_of(entity_id: str, alias_key: str) -> str:
    return "A" + _sha("javmem-alias", entity_id, alias_key)[:16]


# ---------- 一条事实从它的几处说法算出来 ----------


@dataclass(frozen=True)
class ClaimView:
    """算事实用的一处说法，从 fact_claims 读出来的。"""

    claim_id: str
    content: str
    subject_entity_id: str | None
    attribute: str | None
    value: str | None
    occurred_at: str | None
    time_precision: str
    status: str
    speaker: str
    speaker_role: str
    said_from: str
    said_from_epoch: int
    said_to: str
    said_to_epoch: int
    notes: tuple[str, ...]
    extracted_by: str
    l4_version: str
    attributed_to: str | None = None  # 这条说法出自谁（L3 的 speaker）；speaker 是证据那一句是谁说的


def representative(claims: Sequence[ClaimView]) -> ClaimView:
    """代表这条事实的说法：最早说的那一处，同一时刻按说法编号。事实的文字、时间、说话人、说法出自谁都取它的。"""
    return min(claims, key=lambda claim: (claim.said_from_epoch, claim.claim_id))


def latest(claims: Sequence[ClaimView]) -> ClaimView:
    """最后一次说的那一处：as_of 取它。"""
    return max(claims, key=lambda claim: (claim.said_to_epoch, claim.claim_id))


def base_status(claims: Iterable[ClaimView]) -> str:
    """有一处是核对过、原话直接说的，就是 verified。"""
    return "verified" if any(claim.status == "verified" for claim in claims) else "inferred"


@dataclass(frozen=True)
class GroupFact:
    """组里的一条事实，和它的每一句证据是什么时候说的。

    主人点过“两边都留”的（D322）：kept 是哪一刻点的，到那时它说过的几句，外部内容后来说的别的值不替代（它自己不因此替代别的）；beside
    是和它一起留的那几条，互相不替代，谁又说了一遍都一样。"""

    fact_id: str
    statements: tuple[Statement, ...]
    frozen: bool
    kept: int | None = None
    beside: frozenset[str] = frozenset()
    # 兼容旧版 pipeline.merge.GroupFact 的构造方式。新代码把这些信息放在 Statement 里，
    # 旧调用仍可能传入 owner/external 的时间集合，初始化时统一转换成 Statement。
    owner: frozenset[int] = frozenset()
    external: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        converted: list[Statement] = []
        changed = False
        for statement in self.statements:
            if isinstance(statement, Statement):
                converted.append(statement)
                continue
            epoch, at = statement[:2]  # type: ignore[index]
            converted.append(Statement(epoch, at, owner=epoch in self.owner, external=epoch in self.external))
            changed = True
        if changed:
            object.__setattr__(self, "statements", tuple(converted))
        if not self.owner:
            object.__setattr__(self, "owner", frozenset(one.epoch for one in converted if one.owner))
        if not self.external:
            object.__setattr__(self, "external", frozenset(one.epoch for one in converted if one.external))

    @property
    def last(self) -> int:
        return max(one.epoch for one in self.statements)

    @property
    def latest(self) -> tuple[Statement, ...]:
        """最后那一分钟说的几句。"""
        last = self.last
        return tuple(one for one in self.statements if one.epoch == last)


@dataclass(frozen=True)
class Succession:
    """一组事实的新旧：谁被谁替代、在什么时候；哪些和冻结的、主人原话的冲突，待确认。"""

    superseded: dict[str, tuple[str, str]]  # 事实 → (替代它的, 替代的时间)
    conflicts: list[tuple[str, str]]  # (冻结的或者主人原话的, 比它晚说的)


def succession(facts: Sequence[GroupFact], switched: Collection[tuple[str, str]] = ()) -> Succession:
    """按每一句算：一条事实最后一次被说之后，同组别的值第一次被说的那一句替代它，替代的时间就是那一句的说话时间。

    之后再没有别的值被说的，现行。说话时间只到分钟：同一分钟里，同一个包的两条消息照小节、行号分先后（“11-15 出货”紧接着
    “说错了，11-20”，后一条替代前一条），别的分不出（said_after），几条都现行：同一条消息里列的几档、两个 Bot 同一分钟说的。
    冻结的不替代，它最后一次被说之后又被说过的别的值，都和它冲突。

    外部内容不替代主人原话（D204）：没冻结、有主人原话的那条，它最后一次被说之后，按先后看别的值的每一句：外部的那一句
    （没冻结的别的事实说的、那条消息里说它的全是外部内容）不替代它，记下冲突，接着往后看；碰到第一句不是外部的，照常替代它，
    前面记下的都不算了（它已经不现行）；一直没碰到的，它现行，记下的每一条都和它冲突（一条只记一次）。主人最后一次说它以后、它
    最后一次被说以前，别的值有过不是外部的一句的，不护着：那是主人（或者 Bot、同事）已经换掉了，后来只是外部内容又说回来（审阅
    第 1 条）。护着的，它最后一次要是 Bot、同事说的（照旧账又念了一遍），不算主人答过：他最后一次说、外部自己又说回来以后，外部说的
    那几句照旧记下，等着问的那几条也不算被念的那一遍替代（D322 的复核）；冻结的、主人说过的也一样。主人定过照外部改的那几句，传进来
    以前就当成他自己说的了（D322，写账那边的 _vouched）。

    组里每一句只排一次序（said_key，再按事实编号），每条事实从它最后一次被说的地方往后二分着找，一句一句看到头一句算数的就停
    （收件变慢第二轮：一组几千条时，以前每写进一条都要比几千万次）。同一个编号传了两份的（写账不会这样传）跳过自己的。ISO 写法
    是空的（只有手改过的决定文件导进来才会有）排在同一时刻的最前面，不拿空的去和字符串比。
    """
    superseded: dict[str, tuple[str, str]] = {}
    conflicts: list[tuple[str, str]] = []
    said = sorted(
        ((one, fact.fact_id) for fact in facts for one in fact.statements),
        key=lambda item: (*said_key(item[0]), item[1]),
    )
    epochs = [one.epoch for one, _ in said]
    spots = [said_key(one)[:4] for one, _ in said]
    frozen_ids = {fact.fact_id for fact in facts if fact.frozen}

    def after(spoken: Sequence[Statement]) -> tuple[range, range]:
        """比这几句（在同一分钟里说的）都后说的，在 said 里的下标：这一分钟里同一个包往后的几条消息，和往后的每一分钟。"""
        epoch = spoken[0].epoch
        later = range(bisect_right(epochs, epoch), len(said))
        places = [one.place for one in spoken if one.place is not None]
        if len(places) < len(spoken) or len({place[0] for place in places}) > 1:
            return range(0), later
        packet, section, line = max(places)
        end = bisect_right(spots, (epoch, packet, math.inf, math.inf))
        return range(bisect_right(spots, (epoch, packet, section, line)), end), later

    switched_pairs = frozenset(switched)

    def outside(owner_fact: str, index: int) -> bool:
        """这一句对主人原话那条不算数：没冻结的事实说的，全是外部内容。"""
        one, other = said[index]
        return other not in frozen_ids and one.external and (owner_fact, other) not in switched_pairs

    def others_since(fact: GroupFact, spoken: Sequence[Statement]) -> Iterator[int]:
        """这几句里最后那一分钟说的以后、这条事实最后一次被说以前，别的值的每一句（主人点过一起留的不算），在 said 里的下标。"""
        minute, later = after(fact.latest)
        last = max(one.epoch for one in spoken)
        then, since = after([one for one in spoken if one.epoch == last])
        return (
            index
            for block in (then, range(since.start, later.start))
            for index in block
            if index not in minute and said[index][1] != fact.fact_id and said[index][1] not in fact.beside
        )

    for fact in sorted(facts, key=lambda item: item.fact_id):
        if not fact.statements:
            if any(fact_id != fact.fact_id for _, fact_id in said):
                raise ValueError(f"{fact.fact_id} 一句说话时间都没有")  # 以前在这里取最后一次被说，报的也是 ValueError
            continue
        minute, later = after(fact.latest)
        guarded = False
        waiting: dict[str, None] = {}
        own = [one for one in fact.statements if one.owner or fact.kept is not None and one.epoch <= fact.kept]
        if own:  # 主人原话（D204）：主人最后一次说它以后没被换掉过的，外部的那几句不替代它
            guarded = all(outside(fact.fact_id, index) for index in others_since(fact, own))
        if guarded:  # 后来 Bot、同事又念了一遍的，不算他答过：他说过、外部自己又说回来以后，外部说的别的照旧等着问
            again = [*own, *(one for one in fact.statements if one.external and not one.echo)]
            waiting = dict.fromkeys(said[index][1] for index in others_since(fact, again))
        upcoming = (index for block in (minute, later) for index in block if said[index][1] != fact.fact_id)
        if fact.frozen:
            # 比它晚说的别的值都和它冲突；也冻结了的不算：两条主人都冻结了，都现行，不进待确认
            against = {said[index][1] for index in upcoming} | set(waiting)
            conflicts.extend((fact.fact_id, other) for other in sorted(against) if other not in frozen_ids)
            continue
        for index in upcoming:
            one, other = said[index]
            if other in fact.beside:  # 主人点过两边都留
                continue
            if guarded and outside(fact.fact_id, index):
                waiting[other] = None
                continue
            if one.echo:  # 他定过不用的那一边，Bot 又念了一遍：不算把谁换掉
                continue
            superseded[fact.fact_id] = (other, one.at)  # type: ignore[assignment]
            break
        else:
            conflicts.extend((fact.fact_id, other) for other in sorted(waiting))
    asked: dict[str, set[str]] = {}  # 等着问的那一条 → 和它对不上的原值
    for old, new in conflicts:
        asked.setdefault(new, set()).add(old)
    for fact in facts:
        if superseded.get(fact.fact_id, ("", ""))[0] not in asked.get(fact.fact_id, ()):
            continue
        # 原来那条又念了一遍，不算把它换掉：接着往后看第一句别的
        minute, later = after(fact.latest)
        found = next(
            (
                (other, one.at)
                for block in (minute, later)
                for index in block
                for one, other in (said[index],)
                if other != fact.fact_id
                and other not in fact.beside
                and other not in asked[fact.fact_id]
                and not one.echo
            ),
            None,
        )
        if found is None:
            del superseded[fact.fact_id]
        else:
            superseded[fact.fact_id] = found  # type: ignore[assignment]
    return Succession(superseded, conflicts)


# ---------- 关系（J4.4）：不碰账本的那一半，写账本的在 javmem.application.extraction.write ----------
#
# 写账的单位是一处说法（relation_claims）：L3 在某个窗口抽出、过了 L4 的一条关系。关系（relations）是同一条关系、
# 同一段的几处说法合起来的（D115，和打分的合法一样），每一列、证据都从它的说法算出来，所以重写一个窗口、几个窗口
# 换个先后写，结果都一样。
#
# - 同一条关系（relation_identity）：可见范围、主体、关系、客体一样（D30：范围不同的不合并），亲属还要具体说法一样，
#   负责以后有了“代表哪一家”也算进去（D118）。
# - 判新旧的组（relation_group_key）：同一时间一个的只有托管于（一样东西同一时间放一家，按主体）、负责（一样东西同一时间
#   一个人管，按客体加代表哪一家，人和 Bot 一组；定义卡卡 2、卡 3，R12）、隶属于（一个部门、一家分公司同一时间只归一家，
#   按主体；卡 7，D210）。别的关系同一时间可以几个，一条关系自己一组。
# - 走一遍（relation_timeline）：一组里所有的说法按说的先后走：
#   - 写了结束的（标已结束，或者结束日子在说这句话那天或以前；还没到的到期日不算），这一段就到它为止，后来又说起是另一段
#     （卡 3 的 D101）；后来说起的开始日子不晚于前面某一段的结束，是又说了一遍那一段，归那一段（自己写的结束比那一段的开始
#     还早的不是，是后来补说的更早的一段，另起，H3.23 A8；主人在纠正的还归那一段，改它的日子）；说的是现在这一段开始以前
#     就结束了的旧事，另起一段，不结束现在这一段；没写开始日子、又说它结束了的，结束日子的写法和前面已经结束的哪一段一样
#     （最近的那一段，冻结的不算），也是又说了一遍那一段，归那一段（J4.6，真调测试题 K25）。“开始以前”要现在这一段写了
#     开始日子，或者早于同一条关系已经结束了的某一段，才看得出：看不出的照说话的先后，后说的结束就结束这一段（和 D153
#     第 1 条“有一句没写的照说话的先后”一样；打分的 D115 合法也是这样，先这样定）。
#   - 写着的日子前后接不上的是两段（D342）：现在这一段说好到哪天（还没到的到期日），后说的从更晚的一天开始，这一段就到说好的那天，
#     后说的另起一段；后说的说好到哪天、早于现在这一段的开始，是前面的一段，另起。说的时候到没到那天都一样。主人在纠正的不分，改的
#     是那一段的日子；冻结着的不结束它，后说的等主人定；外部内容写的日子改不了主人说过的、冻结着的那一段。
#   - 冻结着、没结束的（主人冻结的那一行上原来的说法，没有说法的冻结关系放进来的那一处）一直现行，和不被顶掉一样：
#     别人后来说它结束了，不结束它，说结束的那一处自己一段、进待确认（frozen_conflict）；它也不归到别人已经结束了的那一段
#     里去。别人又说起它（没写结束），照常接上。
#   - 同一时间一个的组，新开的一段碰上别人正管着：同一句话里说的（两处说法有同一句证据、都说它还在，不看 L3 写的先后，后面还没
#     走到的那一处也算），两个都留着、都进待确认（R12：A 或 B；“从甲转到乙”说甲结束了的不是，那一处先走）；两边都写了开始
#     日子、新的开始得更早的，只补历史，现在的不动（D153 第 1 条）；正管着的冻结着，新的进待确认（D12），没冻结的照常被新的
#     顶掉；别的照常顶掉：正管着的那段结束，结束日子取新的那段的开始日子，没写的取说这句话那天、记成“约”（R37、5.10），比它自己的
#     开始还早的（说好以后才开始、没到那天就换了，D342）空着。暂停着的也照样被顶掉（R36）。
#   - 主人亲口说的那一段（没冻结，有一处说法的证据里有主人自己说的话），后来全是外部内容（邮件、转发、附件）的那一处说了别家、
#     说它结束了：不顶掉、不结束，说的那一处自己一段、进待确认（和冻结的一样是 frozen_conflict），主人定了才换（D204 的事实那一
#     套，H3.23 A9）；外部又说了第三家的，只等最后说的那一家。主人、Bot、同事自己也这么说了，照常顶掉、结束；主人说的那一段，他自己
#     又说了一遍、外部自己又说回来了，外部说的那几处算被它替代了，Bot、同事又说一遍的不算，照旧问；那一段不再现行了，就不用问了。
#     主人、Bot、同事说的，照没有外部内容那样算：等主人定的不算“正管着的”，外部内容写的日子不拿来压主人的话。外部先说、主人后说，
#     没写日子的主人的顶掉外部的；外部写的开始日子更晚的、外部说它哪天结束了的，主人的算数，外部那一处留着问。
#     主人定过的：照外部改的，那几处从此当主人说的；留原来的，那几处不算、不占位子，以后也不会自己又现行；两边都留的，并排。
#     外部对外部、只补历史的照旧。
#     说的就是主人那一条、差在停没停、把哪天开始的说早了（D322）：也自己一段、先问，两样分开问，停没停只问最后说的；冻结着的也这样。
# - 一段的各列（summarize_segment）：开始日子取有日子的里面最早的，同一天的取最准的；写了结束的那一处给结束日子，没有的
#   取最后说的那一处写的结束日子（还没到的到期日）；状态有结束的是已结束，不然取最后说的那一处的（生效、暂停）；暂停那天
#   取最后一段连着的暂停里最早那一处的（D153 第 3 条）；有一处核对过就是核对过；说话人、说法出自谁取最早说的那一处。主人说过的
#   一段，外部内容写的日子不盖过主人、Bot 写的（A9）。开始、到期日对不上的只留一头：外部内容写的让着别人写的，别的听后说的（D342）。
# - 编号：R 加 merge_key 的前 16 位，键是“同一条关系 + 这一段最早那一句证据”。一条关系的两段也可能从同一句开始（L3 在
#   一个窗口里把它给了两次，一处写了结束、一处没写）：先到的那段用这个键，后面的键里再加它最早那处说法的编号
#   （javmem.application.extraction.write，编号不撞）。

RELATION_RULE_PREFIX = "L5-relation"  # 写关系的规则都以它开头：打分看规则表里有没有，认这本账是不是写关系的代码写的
L3_RELATION_STATES = {"生效": "active", "暂停": "paused", "已结束": "ended"}  # L3 的状态 → 账本的（query-api 4.2）
KINSHIP = "亲属"
# 同一时间一个的：按哪一头分组（定义卡卡 2、卡 3；隶属于是卡 7，D210：一个部门同一时间只归一家）
ONE_AT_A_TIME = {"托管于": "subject", "负责": "object", "隶属于": "subject"}


def relation_identity(
    scope: Scope,
    subject_id: str,
    relation_type: str,
    object_id: str,
    *,
    kinship: str | None = None,
    org_id: str | None = None,
) -> str:
    """同一条关系的键（不分段）。亲属的具体说法按比对写法比；不是亲属的不看 kinship。"""
    kin = key_text(kinship) if relation_type == KINSHIP else ""
    return _sha("javmem-relation-identity", scope_key(scope), subject_id, relation_type, object_id, kin, org_id or "")


def relation_group_key(
    scope: Scope, relation_type: str, subject_id: str, object_id: str, *, org_id: str | None = None, identity: str = ""
) -> str:
    """判新旧的组：同一时间一个的按卡上那一头（负责另加代表哪一家，看不出的是主人这边，D153 第 2 条）；别的关系一条自己一组
    （就是 identity）。软变化找旧的（javmem.application.extraction.soft.find）也按它找同一组。"""
    side = ONE_AT_A_TIME.get(relation_type)
    if side is None:
        return identity
    end = subject_id if side == "subject" else object_id
    return _sha(
        "javmem-relation-group", scope_key(scope), relation_type, end, org_id or "" if relation_type == "负责" else ""
    )


def relation_merge_key(identity: str, anchor: str) -> str:
    """一段的键：同一条关系 + 这一段最早那一句证据的句子编号。"""
    return _sha("javmem-relation", identity, anchor)


def relation_id_of(key: str) -> str:
    return "R" + key[:16]
