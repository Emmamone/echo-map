# -*- coding: utf-8 -*-
"""检索：处境匹配。

用户说「我被裁了」，不匹配「裁员」这个词，而是认出「失去位置 / 被否定」，
再去命中他被贬黄州那一段。

打分三路：
  1. 处境维度对上（主信号，权重最高）
  2. 字面二元组重叠（兜底：用户直接提到「乌台诗案」「赤壁」）
  3. 卡上的人工标签被原样提到（比如「穷」「被冤枉」）
"""

from __future__ import annotations

from typing import Any

from persona import dims, config


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / (len(a) ** 0.6)


def score(card: dict[str, Any], message: str) -> list[tuple[float, dict[str, Any], list[str]]]:
    hits = dims.detect(message, top=3)
    qgrams = dims.bigrams(message)
    scored = []
    for a in card.get("anecdotes", []):
        adims = a.get("dims") or []
        matched = [d for d, _s in hits if d in adims]
        s = sum(sc for d, sc in hits if d in adims) * 2.6

        s += 1.3 * _overlap(qgrams, dims.bigrams(a.get("title", "") + a.get("detail", "")))
        for tag in a.get("tags") or []:
            if tag and tag in message:
                s += 2.0
        if a.get("title") and a["title"] in message:
            s += 6.0
        scored.append((s, a, matched))
    scored.sort(key=lambda x: -x[0])
    return scored


def pick(card: dict[str, Any], message: str, k: int = 3,
         min_score: float = 2.0) -> tuple[list[dict[str, Any]], list[str]]:
    """返回 (选中的往事, 认出的处境维度)。没有够格的就返回空，不硬凑。"""
    hits = dims.detect(message, top=3)
    dim_names = [d for d, _ in hits]
    scored = score(card, message)
    picked = [a for s, a, _m in scored if s >= min_score][:k]
    if not picked:
        # 处境没认出来时，退回字面相似；再没有就算了，不硬塞往事。
        picked = [a for s, a, _m in scored if s > 0.6][:2]
    return picked, dim_names


def memory_text(picked: list[dict[str, Any]]) -> str:
    if not picked:
        return ""
    lines, used = [], 0
    for a in picked:
        year = a.get("year") or 0
        when = f"公元前{-year}年" if year < 0 else (f"{year}年" if year else "那几年")
        detail = a.get("detail", "")
        if len(detail) > 110:
            detail = detail[:110] + "……"
        line = f"· {when}，{a.get('title', '')}：{detail}"
        if used + len(line) > config.MEMORY_BUDGET:
            break
        lines.append(line)
        used += len(line)
    return "\n".join(lines)
