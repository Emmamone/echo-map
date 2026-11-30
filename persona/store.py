# -*- coding: utf-8 -*-
"""人物包仓库：persona_packs/<id>/card.json

一张观点卡一个文件，生成一次就落盘；之后对话只读它，不再联网、不再生成。
写入用「临时文件 + os.replace」原子替换，中途失败不会留下半个包。
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from persona import config


def pack_dir(pid: str) -> str:
    return os.path.join(config.PACKS, pid)


def card_path(pid: str) -> str:
    return os.path.join(pack_dir(pid), "card.json")


def exists(pid: str) -> bool:
    return os.path.exists(card_path(pid))


def load(pid: str) -> dict[str, Any] | None:
    path = card_path(pid)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            card = json.load(f)
    except (json.JSONDecodeError, OSError):
        return None
    _refresh_dims(card)
    return card


def _refresh_dims(card: dict[str, Any]) -> None:
    """处境维度在读盘时重算：改了词表不用重新生成人物包。"""
    from persona import dims

    for a in card.get("anecdotes") or []:
        found: set[str] = set()
        for t in a.get("tags") or []:
            found.update(dims.normalize_tag(str(t)))
        for d, _s in dims.detect(f"{a.get('title', '')} {a.get('detail', '')}", top=3):
            found.add(d)
        a["dims"] = sorted(found)[:4]


def save(card: dict[str, Any]) -> str:
    pid = card["id"]
    dst = pack_dir(pid)
    os.makedirs(dst, exist_ok=True)
    path = card_path(pid)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(card, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def remove(pid: str) -> bool:
    path = card_path(pid)
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def summary(pid: str) -> dict[str, Any]:
    card = load(pid)
    if not card:
        return {"ready": False}
    return {
        "ready": True,
        "built": card.get("source", {}).get("built", ""),
        "anecdotes": len(card.get("anecdotes", [])),
        "complete": bool(card.get("source", {}).get("complete", True)),
        "level": card.get("source", {}).get("level", ""),
    }


def new_source(level: str, complete: bool, urls: list[str], note: str = "") -> dict[str, Any]:
    return {
        "level": level,
        "complete": complete,
        "urls": urls,
        "note": note,
        "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "version": config.BUILD_VERSION,
    }
