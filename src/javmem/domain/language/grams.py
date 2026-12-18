"""按相邻字符生成匹配单元，分词与文本规整由各业务决定。"""

_BIGRAM_WIDTH = 2


def character_bigrams(text: str) -> set[str]:
    """返回去重的相邻字符对。单个字符保留为一组，空文本不提供证据。"""
    if len(text) < _BIGRAM_WIDTH:
        return {text} if text else set()
    return {text[index : index + _BIGRAM_WIDTH] for index in range(len(text) - _BIGRAM_WIDTH + 1)}
