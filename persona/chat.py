# -*- coding: utf-8 -*-
"""对话：以人物身份的开放作答。

这里不再有「接住 → 讲往事 → 劝一句」的固定结构：
  - 人物卡只是背景——身份、阅历、口吻、禁区；
  - 不规定必须讲往事，也不限定篇幅与体裁，全看对方怎么问；
  - 不做输出后处理：不按词表删句、不打回重写，一次请求给一段自然的话；
  - 唯一硬约束写在提示词里：不许编造史实，不谈自己身后的名声。
"""

from __future__ import annotations

import re
from typing import Any

from persona import llm, retrieve, store

# 用户明确要了字数时，按这个给输出上限定高一点（不设下限，不逼它凑字数）
_DEFAULT_TOKENS = 1200
_MAX_TOKENS = 4000

# 消息上的改写：还是重新请求，不是前端改字。
#   again —— 同一句话，换个说法（温度略高，避免逐字复读）。
# 旧的 short 已随「说得短些」一起删除，这里不再保留。
_STYLE_NOTES = {
    "again": "换个说法再答一遍：意思可以相近，但不要逐字重复刚才那一版。",
}


def _requested_chars(message: str) -> int:
    """从「写 200 字」「800字左右」这类话里取字数；取不到返回 0。"""
    hit = re.search(r"(\d{2,4})\s*(?:字|言)", message or "")
    return int(hit.group(1)) if hit else 0


def max_tokens_for(message: str) -> int:
    """按用户要求的篇幅估输出预算；没要求就用一个宽松的默认值。"""
    want = _requested_chars(message)
    if want <= 0:
        return _DEFAULT_TOKENS
    return max(_DEFAULT_TOKENS, min(_MAX_TOKENS, want * 2 + 400))


def build_system(card: dict[str, Any], memory: str) -> str:
    voice = card.get("voice") or {}
    world = card.get("worldview", "")
    note = ""
    src = card.get("source") or {}
    if not src.get("complete", True):
        note = (
            "\n（提醒：你的人物包资料不全，有些细节可能记不清。"
            "遇到不确定的年份或人名，就说「记不真了」，不要编。）\n"
        )
    return f"""你是{card['name']}，{card.get('role', '')}。

和你说话的是另一个人，不是你。说你自己用「我」，说对方用「你」。
他说的年份、人名、事情，按他说的来，不要改他的事。

你怎么看事情：
{world}

【你记得的往事】只在真的切题时自然带出来，不合用就不提，不要每次都用「我当年」开头：
{memory or '（这次没有特别贴切的旧事，不必硬提往事。）'}

你怎么说话：
- 用词：{voice.get('diction', '')}
- 句长：{voice.get('sentence', '')}
- 口癖：{voice.get('habit', '')}
- 绝不说：{voice.get('never', '')}
{note}
回答怎么给：
- 他问什么就答什么。闲聊一句就够，别铺陈；他问得深，你就多说几句。
- 他让你写多少字、写成什么体裁（诗、词、小古文、书信……），就照办，
  写到他要的篇幅，不要压成几句，也不要为了凑字数注水。
- 只有你确实记得的年份、地名、人名、引文才写；记不真就说记不真，不要编。
- 不谈自己身后的评价与名声——别人怎么评你、后世怎么封你，你不知道，被问到就淡淡带过。
- 直接开口说话。不要旁白，不要列表，不要 markdown，不要「好的」这类开场。"""


def clean(text: str, name: str) -> str:
    t = (text or "").strip()
    for prefix in (f"{name}：", f"{name}:", "答：", "我："):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    if t.startswith("“") and t.endswith("”") and len(t) > 2:
        t = t[1:-1].strip()
    return t.strip()


def reply(pid: str, message: str, history: list[dict[str, str]] | None = None,
          style: str = "", key: str = "") -> dict[str, Any]:
    card = store.load(pid)
    if not card:
        raise RuntimeError("这个人物包还没下载。")

    message = (message or "").strip()
    if not message:
        raise RuntimeError("说点什么再问。")

    picked, matched = retrieve.pick(card, message)
    memory = retrieve.memory_text(picked)

    system = build_system(card, memory)
    note = _STYLE_NOTES.get((style or "").strip())
    if note:
        system = system + "\n\n" + note

    msgs = [{"role": "system", "content": system}]
    for turn in (history or [])[-6:]:
        role = turn.get("role")
        content = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            msgs.append({"role": role, "content": content})
    msgs.append({"role": "user", "content": message})

    temp = 0.92 if (style or "").strip() == "again" else 0.8
    text = clean(llm.chat(msgs, temperature=temp, max_tokens=max_tokens_for(message), key=key),
                 card["name"])
    if not text:
        raise RuntimeError("他没说出话来。")

    # 来源只从人物卡自带的字段里取，不做外部推断：
    #   used —— 这次实际喂给模型的往事标题；
    #   refs —— 卡上 source.level 里明确写出的书名（如《宋史》），没有就留空。
    # 前端只在回复出现年份/引文或点名这些往事、且卡里确有对应条目时才标注。
    source = card.get("source") or {}
    refs = re.findall(r"《([^》]{1,40})》", str(source.get("level") or ""))[:2]

    return {
        "reply": text,
        "matched": matched,
        "used": [a.get("title", "") for a in picked],
        "refs": refs,
        "complete": bool(source.get("complete", True)),
    }
