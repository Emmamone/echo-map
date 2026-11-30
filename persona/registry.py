# -*- coding: utf-8 -*-
"""名单：177 人全部来自网站既有的人物库（data/characters.py）。

这里不再复制一份名单，避免两处不同步；只维护「谁能下载」和「谁绑了推荐网址」。

P0 只放苏轼一个人（跑通链路），其余 176 位先排队。
要放行一批人，改 PILOT_IDS 即可；生成是逐人按需的，不预生成。
"""

from __future__ import annotations

from typing import Any

from data.characters import all_characters, get_character
from persona import store

# P0：先跑通一个人。加 id 就多放行一个（每人首次生成约 2-4 分钟）。
PILOT_IDS = {"sushi"}

# 绑定的推荐网址（priority 2）：人工核对过、正文可靠的页面。
# 例如 {"sushi": ["https://www.dpm.org.cn/..."], "luxun": [...]}
BINDINGS: dict[str, list[str]] = {}

ERA_ORDER = ("古代", "近代", "现代")


def people() -> list[dict[str, Any]]:
    out = []
    for c in all_characters():
        st = store.summary(c["id"])
        tags = c.get("tags") or {}
        out.append({
            "id": c["id"],
            "name": c["name"],
            "role": c.get("role", ""),
            "summary": c.get("summary", ""),
            "color": c.get("color", "#6ea8fe"),
            "era": tags.get("era", ""),
            "field": tags.get("field", ""),
            "region": tags.get("region", ""),
            "available": c["id"] in PILOT_IDS,
            "has_source": c["id"] in BINDINGS,
            **st,
        })
    out.sort(key=lambda p: (not p["available"], ERA_ORDER.index(p["era"]) if p["era"] in ERA_ORDER else 9, p["name"]))
    return out


def get(pid: str) -> dict[str, Any] | None:
    return get_character(pid)


def is_pilot(pid: str) -> bool:
    return pid in PILOT_IDS


def bindings(pid: str) -> list[str]:
    return BINDINGS.get(pid, [])
