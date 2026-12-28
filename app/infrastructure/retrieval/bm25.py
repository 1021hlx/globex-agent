"""应用层 BM25：Unicode 词项、完整型号、汉字/假名二元词项。"""
from __future__ import annotations
from collections import Counter, defaultdict
from functools import lru_cache
import math
import re
import unicodedata

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\u3005\U00020000-\U0002ffff]+")
_WORD = re.compile(r"[^\W_]+(?:[-_.][^\W_]+)*", re.UNICODE)


def terms(text: str) -> list[str]:
    # 统一全角型号与组合重音，同时保留语义不同的重音字母；不擅自音译。
    value = unicodedata.normalize("NFKC", text).casefold()
    tokens = _WORD.findall(_CJK.sub(" ", value))
    for segment in _CJK.findall(value):
        tokens.extend(segment[i:i+2] for i in range(len(segment)-1))
        if len(segment) == 1:
            tokens.append(segment)
    return tokens


def _subwords(words) -> list[str]:
    # 德语/荷兰语/瑞典语常把商品名写成复合词。字符字段仅辅助召回，
    # 数字及带连接符的型号不拆分，避免 WH-1000XM5 与其它型号靠片段混淆。
    return [word[i:i+3] for word in words if word.isalpha() and 5 <= len(word) <= 64
            for i in range(len(word)-2)]


@lru_cache(maxsize=8192)
def _document_terms(text, tokenizer):
    # 只缓存不可变正文派生的词项；库存/报价仍逐次读取权威数据。
    # tokenizer 也是键的一部分，离线消融使用旧分词器时不会串用缓存。
    words = tokenizer(text)
    return Counter(words), Counter(_subwords(words))


def _statistics(documents):
    lengths = [sum(doc.values()) for doc in documents]
    average = sum(lengths) / max(1, len(documents))
    postings = defaultdict(list)
    for index, doc in enumerate(documents):
        for term, frequency in doc.items():
            postings[term].append((index, frequency))
    return lengths, average, dict(postings)


@lru_cache(maxsize=2)
def _corpus(texts, tokenizer):
    # 目录顺序、正文或分词器变化时重算。不缓存价格、库存或买家查询。
    fields = [_document_terms(text, tokenizer) for text in texts]
    return _statistics([f[0] for f in fields]), _statistics([f[1] for f in fields])


def _field_scores(query_terms, statistics, *, k1, b):
    lengths, average, postings = statistics
    scored = [0.] * len(lengths)
    for term in query_terms:
        matches = postings.get(term, ())
        idf = math.log(1 + (len(lengths) - len(matches) + .5) / (len(matches) + .5))
        for index, frequency in matches:
            scored[index] += idf * frequency * (k1 + 1) / (frequency + k1 * (1-b + b*lengths[index]/max(average, 1)))
    return scored


def bm25_rank(query: str, products: list, *, k1: float = 1.2, b: float = .75,
              subword_weight: float = .25) -> list[tuple[float, object]]:
    if not math.isfinite(subword_weight) or subword_weight < 0:
        raise ValueError("子词权重必须为有限非负数")
    words, subwords = _corpus(tuple(p.searchable_text() for p in products), terms)
    query_words = set(terms(query))
    word_scores = _field_scores(query_words, words, k1=k1, b=b)
    query_subwords = set(_subwords(query_words))
    subword_scores = (_field_scores(query_subwords, subwords, k1=k1, b=b)
                      if subword_weight and query_subwords else [0.] * len(products))
    # 按查询扩展数量归一化，避免长单词产生大量子词后压过完整词项。
    scale = subword_weight / max(1, len(query_subwords) / max(1, len(query_words)))
    scored = [(whole + scale * subword, product)
              for product, whole, subword in zip(products, word_scores, subword_scores)
              if whole + scale * subword > 0]
    return sorted(scored, key=lambda pair: (-pair[0], pair[1].product_id))


def reciprocal_rank_fusion(*rankings: list, k: int = 60, weights=None) -> list:
    weights = tuple(weights) if weights is not None else (1.0,) * len(rankings)
    if (len(weights) != len(rankings) or not any(weights)
            or any(not math.isfinite(w) or w < 0 for w in weights)
            or type(k) is not int or k < 1):
        raise ValueError("融合权重须等长、有限、非负且至少一项大于零；k 须为正整数")
    scores, products = {}, {}
    for ranking, weight in zip(rankings, weights):
        if weight == 0:
            continue
        seen = set()
        for rank, (_, product) in enumerate(ranking, start=1):
            key = product.product_id
            if key in seen:
                continue
            seen.add(key)
            products[key] = product
            scores[key] = scores.get(key, 0) + weight/(k+rank)
    return [(scores[key], products[key]) for key in sorted(scores, key=lambda key: (-scores[key], key))]
