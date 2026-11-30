# -*- coding: utf-8 -*-
"""资料层：按优先级凑出一份能喂给 7B 的材料。

优先级（BRIEF 已定）：
    1. 人工资料卡   persona/notes/<id>.md；没有就用网站既有的人物资料（那是人工写的完整卡）
    2. 绑定网址     registry.BINDINGS，人工核对过的页面
    3. 自动搜索     bing 的 RSS 输出（实测最稳），查询词给名字加引号，否则「苏轼」会被拆成「苏」

每条来源都留痕：level / urls / complete 写进人物包的 source 字段，
拿不到就明说「本次资料不全」，不假装。
"""

from __future__ import annotations

import html
import os
import re
from typing import Any
from urllib.parse import quote

import requests

from persona import config, registry

H = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_DROP = re.compile(r"(?is)<(script|style|nav|footer|header|noscript|svg)[^>]*>.*?</\1>")
_BLOCK = re.compile(r"(?i)</?(p|div|br|li|ul|ol|h[1-6]|tr|table|section|article)\b[^>]*>")
_TAG = re.compile(r"(?s)<[^>]+>")
_JUNK = ("版权", "ICP", "举报", "登录", "注册", "下载APP", "无障碍", "意见反馈",
         "关于我们", "免责声明", "相关搜索", "猜你喜欢", "广告", "扫码")


def clean_html(raw: str) -> str:
    """比 factory/research.py 温和：内联标签直接去掉，不制造空行，
    否则搜索引擎用 <em>苏轼</em> 高亮的名字会被当成短行丢掉。"""
    raw = _DROP.sub(" ", raw)
    raw = _BLOCK.sub("\n", raw)
    raw = _TAG.sub("", raw)
    raw = html.unescape(raw).replace("\xa0", " ")
    lines, seen = [], set()
    for ln in raw.splitlines():
        s = re.sub(r"[ \t\u3000]+", " ", ln).strip()
        if len(s) < 8 or s in seen or any(j in s for j in _JUNK):
            continue
        seen.add(s)
        lines.append(s)
    return "\n".join(lines)


def _get(url: str, timeout: int = 12) -> str:
    try:
        r = requests.get(url, headers=H, timeout=timeout)
        r.encoding = r.apparent_encoding or "utf-8"
        return r.text if r.status_code == 200 else ""
    except Exception:  # noqa: BLE001 - 任何网络失败都走降级
        return ""


def manual_note(pid: str) -> str:
    path = os.path.join(config.NOTES, f"{pid}.md")
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def site_card(char: dict[str, Any]) -> str:
    """把网站已有的人物资料压成一张紧凑的资料卡。

    这份数据本来就是人工写的（完整卡 16 人 / 轻量卡 161 人），
    论据库直接从这里起步，不再去网上重抓一遍生平。
    """
    name = char["name"]
    lines = [f"{name}，{char.get('role', '')}。{char.get('summary', '')}"]

    if char.get("locations"):
        bits = [f"{l.get('year', '')} {l.get('name', '')}（{l.get('note', '')}）"
                for l in char["locations"]]
        lines.append("生平地点：" + "；".join(bits))

    if char.get("turning_points"):
        for t in char["turning_points"]:
            lines.append(f"转折·{t.get('year', '')} {t.get('title', '')}：{t.get('desc', '')}")

    if char.get("timeline"):
        bits = [f"{t.get('year', '')} {t.get('event', '')}" for t in char["timeline"]]
        lines.append("年表：" + "；".join(bits))

    quotes = [d.get("reply", "") for d in (char.get("dialogue") or []) if len(d.get("reply", "")) > 30]
    for q in quotes[:3]:
        lines.append("自述片段：" + q[:110])

    if char.get("voice_line"):
        lines.append("心声：" + char["voice_line"][:110])

    return "\n".join(lines)


def _rss_items(query: str, name: str) -> list[dict[str, str]]:
    url = "https://cn.bing.com/search?q=" + quote(query) + "&format=rss"
    raw = _get(url, timeout=12)
    if not raw:
        return []
    out = []
    for item in re.findall(r"<item>(.*?)</item>", raw, re.S):
        t = re.search(r"<title>(.*?)</title>", item, re.S)
        d = re.search(r"<description>(.*?)</description>", item, re.S)
        li = re.search(r"<link>(.*?)</link>", item, re.S)
        title = html.unescape(_TAG.sub("", t.group(1))).strip() if t else ""
        desc = html.unescape(_TAG.sub("", d.group(1))).strip() if d else ""
        link = html.unescape(li.group(1)).strip() if li else ""
        blob = f"{title}｜{desc}"
        if name and name not in blob:
            continue
        if len(desc) < 30:
            continue
        out.append({"title": title, "desc": desc, "link": link, "blob": blob[:260]})
    return out


def auto_search(name: str) -> tuple[str, list[dict[str, str]]]:
    """名字一定要加引号。实测：不加引号时 bing 会把「苏轼」当成「苏」。

    摘要里带年份的（年表、生卒）信息密度最高，排在前面；
    "百度百科是一部内容开放…"这类站点自我介绍直接丢掉。
    """
    queries = [f'"{name}"', f'"{name}" 生平', f'site:baike.baidu.com "{name}"']
    seen, rows = set(), []
    for q in queries:
        for item in _rss_items(q, name):
            blob = item["blob"]
            if "百度百科是一部" in blob:
                continue
            key = blob[:40]
            if key in seen:
                continue
            seen.add(key)
            years = len(re.findall(r"(?:1[0-9]{3}|[1-9][0-9]{2})年", blob))
            item["score"] = years * 3 + min(len(blob), 260) / 60.0
            rows.append(item)
    rows.sort(key=lambda r: -r["score"])
    text = "\n".join(r["blob"] for r in rows[:10])
    return text, rows


_CHRONO_LINE = re.compile(r"^\s*(前?\d{1,4})年")
_BAD_HOSTS = ("baike.baidu", "zhihu.com", "toutiao.com", "weixin.qq", "douban", "bilibili")


def fetch_chronology(candidates: list[dict[str, str]], name: str,
                     max_year: int = 9999) -> str:
    """从搜索结果里挑一个「年表 / 生平简表」正文页，抽带年份的行。

    摘要只有一两句，年表页能把 30~40 个年份一次给全——有了它，
    论据才写得满，模型也不用自己推年份。
    """
    for c in candidates[:6]:
        link = c.get("link") or ""
        if not link or any(b in link for b in _BAD_HOSTS):
            continue
        title = c.get("title") or ""
        if not any(h in title for h in ("简表", "年表", "生平", "一生", "经历", "履历")):
            continue
        txt = clean_html(_get(link, timeout=15))
        if not txt or name not in txt:
            continue
        lines, seen = [], set()
        for ln in txt.splitlines():
            m = _CHRONO_LINE.match(ln)
            if not m or len(ln) < 12:
                continue
            try:
                y = int(m.group(1))
            except ValueError:
                continue
            if y > max_year + 1:  # 页面自己的时间戳，不是他的事
                continue
            key = m.group(1)
            if key in seen:
                continue
            seen.add(key)
            lines.append(ln[:56])
        if len(lines) >= 8:
            return "\n".join(lines[:45])
    return ""


def fetch_urls(urls: list[str], name: str) -> str:
    parts = []
    for u in urls[:3]:
        txt = clean_html(_get(u, timeout=12))
        if not txt:
            continue
        keep = [ln for ln in txt.splitlines() if name in ln or len(ln) >= 24]
        parts.append("\n".join(keep[:40]))
    return "\n".join(parts)


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in ("。", "；", "\n", "，"):
        idx = cut.rfind(mark)
        if idx > limit * 0.6:
            return cut[: idx + 1]
    return cut


def collect(char: dict[str, Any]) -> dict[str, Any]:
    """返回 {material, level, complete, urls, note}。"""
    pid = char["id"]
    name = char["name"]

    note = manual_note(pid)
    card = site_card(char)
    base = note or card
    base_level = "人工资料卡" if note else ("站内人物资料" if card else "")

    bound = registry.bindings(pid)
    url_text = fetch_urls(bound, name) if bound else ""
    search_text, candidates = auto_search(name)
    years = []
    for key in ("locations", "timeline", "turning_points"):
        for row in char.get(key) or []:
            s = str(row.get("year") or "")
            digits = "".join(ch for ch in s if ch.isdigit())
            if digits:
                years.append(int(digits))
    chrono = fetch_chronology(candidates, name, max(years) if years else 9999)

    blocks: list[str] = []
    if base:
        blocks.append(("人工资料卡" if note else "站内人物资料", _clip(base, 600)))
    if chrono:
        blocks.append(("生平年表", _clip(chrono, 1500)))
    if search_text:
        blocks.append(("网页摘要", _clip(search_text, 220)))
    if url_text:
        blocks.append(("推荐网址", _clip(url_text, 160)))

    material = "\n\n".join(f"【{title}】\n{body}" for title, body in blocks)
    material = _clip(material, config.MATERIAL_BUDGET)

    has_web = bool(url_text or search_text or chrono)
    if base and has_web:
        level = f"{base_level} + 推荐网址 + 自动检索" if url_text else f"{base_level} + 自动检索"
        complete = True
        warn = ""
    elif base:
        level = f"{base_level}（未联网补充）"
        complete = True
        warn = "本次没拿到网上补充资料，只用了站内资料。"
    elif has_web:
        level = "自动检索"
        complete = len(search_text) + len(chrono) >= 600
        warn = "" if complete else "本次资料不全，只抓到少量网页摘要。"
    else:
        level = "模型自身知识"
        complete = False
        warn = "本次资料不全：没有站内资料，也没抓到网页，只能用模型自身知识。"

    return {
        "material": material,
        "level": level,
        "complete": complete,
        "urls": bound,
        "note": warn,
        "chars": len(material),
    }
