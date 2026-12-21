"""Dependency-free CJK bigram + ASCII word tokenizer.

MaxKB uses jieba at write time and PostgreSQL's ``simple`` text-search
configuration. MiniKB keeps the same lexical idea but replaces those services
with deterministic character bigrams for Chinese and lowercase ASCII words.
This is intentionally small enough to audit and has no dictionary dependency.
"""

from __future__ import annotations

import re
import unicodedata

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_ASCII_WORD = re.compile(r"[a-z0-9]+")

_EN_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "by",
        "with",
        "from",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "does",
        "do",
        "did",
        "can",
        "could",
        "should",
        "i",
        "me",
        "my",
        "we",
        "our",
        "you",
        "your",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
    ]
)
_ZH_STOP_BIGRAMS = frozenset(
    [
        "如何",
        "怎么",
        "怎样",
        "什么",
        "哪些",
        "哪个",
        "哪里",
        "是否",
        "可以",
        "需要",
        "请问",
        "多少",
        "多久",
        "何时",
        "为什么",
        "有没有",
        "能否",
        "以及",
        "或者",
        "但是",
        "如果",
        "因为",
        "所以",
        "我们",
        "你们",
        "他们",
        "这个",
        "那个",
        "一下",
        "进行",
        "关于",
        "对于",
        "应当",
        "应该",
        "必须",
        "分别",
        "相关",
        "具体",
    ]
)
_ZH_STOP_CHARS = frozenset(
    [
        "的",
        "了",
        "吗",
        "呢",
        "和",
        "与",
        "及",
        "或",
        "在",
        "是",
        "有",
        "对",
        "为",
        "按",
        "由",
        "中",
        "上",
        "下",
        "个",
        "请",
        "并",
        "可",
        "以",
        "之",
        "其",
    ]
)


def tokenize(text: str) -> list[str]:
    """Return normalized terms. Bigrams are overlapping; order is preserved."""
    if not text:
        return []
    normalized = unicodedata.normalize("NFKC", text).lower()
    terms: list[str] = []
    terms.extend(word for word in _ASCII_WORD.findall(normalized) if word not in _EN_STOP)
    for run in _CJK_RUN.findall(normalized):
        if len(run) == 1:
            if run not in _ZH_STOP_CHARS:
                terms.append(run)
            continue
        for index in range(len(run) - 1):
            bigram = run[index : index + 2]
            if bigram not in _ZH_STOP_BIGRAMS:
                terms.append(bigram)
    return terms
