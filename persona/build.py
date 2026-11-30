# -*- coding: utf-8 -*-
"""生成器：把一个名字变成一张观点卡。

四步，全部用 json_schema 语法约束（BRIEF：不靠提示词管格式）：
    ① 检索   人工资料卡 > 绑定网址 > 自动搜索
    ② 观点   mode / method / worldview / voice / greeting
    ③ 论据   分两批写 30 段往事（按人生前半/后半切，避免全挤在同一个时期）
    ④ 名句   8-14 条

人物包是草稿，不是成品：写进卡的 source 里标明资料等级与是否完整，
对话时也照实标注「本次资料不全」。
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Callable

from persona import config, dims, llm, methods, registry, sources, store

ProgressFn = Callable[[int, str, str], None]

# 朗读音色档位：只给浏览器语音用的语速/音调，前端缺字段时会自己回退
DEFAULT_SPEECH = {"tier": "middle", "rate": 1.0, "pitch": 0.95}
SPEECH_BY_ID = {
    "sushi": {"tier": "middle", "rate": 1.0, "pitch": 0.95},
    "du-fu": {"tier": "elder", "rate": 0.85, "pitch": 0.8},
    "alexander-the-great": {"tier": "clear", "rate": 1.06, "pitch": 1.12},
    "battuta": {"tier": "clear", "rate": 1.0, "pitch": 1.05},
}

PROFILE_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": ["开解", "推进"]},
        "method": {"type": "string"},
        "worldview": {"type": "string"},
        "voice": {
            "type": "object",
            "properties": {
                "diction": {"type": "string"},
                "sentence": {"type": "string"},
                "habit": {"type": "string"},
                "never": {"type": "string"},
            },
            "required": ["diction", "sentence", "habit", "never"],
        },
        "greeting": {"type": "string"},
    },
    "required": ["mode", "method", "worldview", "voice", "greeting"],
}

ANEC_SCHEMA = {
    "type": "object",
    "properties": {
        "anecdotes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "year": {"type": "integer"},
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["year", "title", "detail", "tags"],
            },
        }
    },
    "required": ["anecdotes"],
}

QUOTES_SCHEMA = {
    "type": "object",
    "properties": {"quotes": {"type": "array", "items": {"type": "string"}}},
    "required": ["quotes"],
}

SYS = ("你在整理史料，不是创作。只写确凿发生过的事；优先用材料里的，"
       "材料没写但你确知的也可以写；不确定的一律不写，不许编年份和细节。")


class BuildError(RuntimeError):
    pass


def _year_int(text: Any) -> int | None:
    s = str(text or "").strip()
    if not s:
        return None
    neg = s.startswith("前")
    digits = "".join(ch for ch in s if ch.isdigit())
    if not digits:
        return None
    v = int(digits)
    return -v if neg else v


def _year_label(year: int) -> str:
    return f"公元前{-year}年" if year < 0 else f"{year}年"


def _span(char: dict[str, Any]) -> tuple[int, int, int]:
    years = [_year_int(x.get("year")) for x in (char.get("locations") or [])]
    years += [_year_int(x.get("year")) for x in (char.get("timeline") or [])]
    years = [y for y in years if y is not None]
    if not years:
        return -500, 1500, 1000
    lo, hi = min(years), max(years)
    tp = [_year_int(x.get("year")) for x in (char.get("turning_points") or [])]
    tp = [y for y in tp if y is not None]
    pivot = tp[0] if tp else lo + (hi - lo) // 2
    return lo, hi, pivot


def _profile_prompt(char: dict[str, Any], material: str, mode: str,
                    method: str | None) -> str:
    name = char["name"]
    if method:
        method_block = (
            f"他开导人的方法已经由人工定好了：「{method}」。\n"
            f"不要改写这个方法，也不要另写一个。\n"
            f"下面输出时 mode 填「{mode}」，method 原样照抄这一句。"
        )
    else:
        method_block = (
            f"请先写出他开导人的方法（method），模式是「{mode}」：\n"
            f"- 必须包含「从哪个角度切入」+「让你做什么动作」，一句话，不超过 45 字。\n"
            f"- 反例（不合格）：「豁达乐观，笑对人生」「心怀天下」——这是形容词，不是方法。"
        )

    return f"""你在为{name}（{char.get('role', '')}）写一张「观点卡」。
这张卡的用途：让他在对话里开导一个带着现实困境来的现代人，不是聊天，是开导。

{method_block}

另外写三样：
1. worldview：180 到 240 字，第一人称。按这个顺序连着写四层：得失成败、死亡、人与人的关系、苦难。
   - 不要编号，不要分条，不要小标题，就像一个人在说话。
   - 全文不超过 260 字。
   - 必须是他这个人才会说的话，不要写成后人评价。
   - 不要出现「我们应该」「我们要学会」这种句子。
   - 始终用「我」自称，不要出现自己的名字。
   - 不要用「人生如梦」「看透」「豁达」「乐观」这类现成词。
   - 不许引用别人的诗，也不要出现外国作家或现代人的句子。
   - 年份和地点以资料为准，不要张冠李戴。
   - 四层里至少有一层要落到一件具体的事上（哪一年、在哪、发生了什么），再讲你怎么看。
2. voice：他怎么说话，四条，都要具体到能被模仿：
   - diction：常用哪些词、爱用哪些虚词，绝不用哪些词（比如现代词）
   - sentence：句子的长短和节奏，一句话说清，不要编具体的字数范围
   - habit：有什么口癖，或者习惯性的转折说法
   - never：绝不说的话（比如「加油」「你要坚强」「想开点」）
3. greeting：他第一次见到一个愁眉苦脸的人，说的第一句话，25 字以内。
   - 用大白话，不要引诗句，不要写成对联，也不要问「你怎么了」这种空话。

资料：
{material}"""


def _anec_prompt(char: dict[str, Any], material: str, count: int, span: str,
                 exclude: list[str], used_years: list[int], note: str = "") -> str:
    name = char["name"]
    ex = ""
    if exclude:
        ex += "以下这些已经写过，不要重复（换一种说法重写同一件事也算重复）：\n" + "、".join(exclude[-40:]) + "\n"
    if used_years:
        ex += "这些年份已经用过了，不要再用：" + "、".join(str(y) for y in sorted(set(used_years))) + "\n"
    note_line = f"\n{note}\n" if note else ""
    return f"""下面是{name}的资料。请挑出 {count} 段具体的往事，将来要用来开导一个现代人。
必须写满 {count} 条。

这一批写：{span}。

要求：
- 一年最多一条，同一年最多写一件，不要写成履历。
- 每条 45 到 85 字，用第一人称写，就像他在跟人讲：哪一年、在哪、我做了什么、我当时说了什么。
  不要写「苏轼如何如何」，也不要写「他从中悟出」「他从此明白」这类总结。
- title 六个字以内，是这件事的名字。
- tags：写这件事里的人处在什么境地。1 到 3 个词，两到四个字。写境况，不要写他的成就、官职或品格。
- 年份只能写资料里出现过的年份，不要自己推。
- 只写确凿发生过的事，不确定的不要写。
{note_line}
{ex}资料：
{material}"""


def _plain(text: str) -> str:
    return "".join(ch for ch in (text or "") if ch.isalnum())


def _quote_verified(quote: str, material: str, blobs: list[str]) -> bool:
    """名句必须能在资料或论据正文里找到六字以上的原文，否则不认。

    7B 会把「自古英雄多磨难」这种流传很广、但不是他写的话算到他头上。
    宁可只剩三五句，也不放一句假的。
    """
    hay = _plain(material) + "".join(_plain(b) for b in blobs)
    q = _plain(quote)
    if len(q) < 6:
        return q and q in hay
    return any(q[i:i + 6] in hay for i in range(len(q) - 5))


def _years_in_material(material: str, lo: int, hi: int) -> list[int]:
    """把资料里出现过的年份抠出来，当作「该写哪几年」的清单。

    7B 的问题不是不会写，是只会写那几个有名的年份（1079、1080、1082 翻来覆去）。
    把年份一个个摆到它面前，它才会去想「1074 年他在密州干了什么」。
    """
    years = set()
    for m in re.finditer(r"(?<!\d)(\d{3,4})年", material or ""):
        y = int(m.group(1))
        if lo - 2 <= y <= hi + 2:
            years.add(y)
    return sorted(years)


def _anec_prompt_years(char: dict[str, Any], material: str, years: list[int],
                       exclude: list[str], used_years: list[int], note: str = "") -> str:
    name = char["name"]
    year_list = "、".join(str(y) for y in years)
    ex = ""
    if exclude:
        ex += "下面这些已经写过，不要再写（换个说法也算重复）：\n" + "、".join(exclude[-40:]) + "\n"
    note_line = f"\n{note}\n" if note else ""
    return f"""下面是{name}的资料。这一批只写这些年份：{year_list}。

对其中你确知发生过事情的年份，各写一条往事；不确定的那一年就直接跳过，不要编。
- 一年最多一条，有几个能写的就写几条。
- 每条 45 到 85 字，用第一人称写，就像他在跟人讲：哪一年、在哪、我做了什么、我当时说了什么。
  不要写「苏轼如何如何」，也不要写「他从中悟出」「他从此明白」这类总结。
- title 六个字以内，是这件事的名字。
- tags：写这件事里的人处在什么境地。1 到 3 个词，两到四个字。写境况，不要写成就、官职或品格。
{note_line}
{ex}资料：
{material}"""


def _quotes_prompt(char: dict[str, Any], material: str, count: int = 10) -> str:
    return f"""从下面{char['name']}的资料里，挑出 {count} 句他本人写下或说过的名句。
只挑确凿的：不要挑别人评价他的话，不要把别人的诗句算在他头上，也不要自己造。
每句不超过 40 字，不要写出处，不要解释。

资料：
{material}"""


def _similar(a: str, b: str) -> float:
    ga, gb = dims.bigrams(a), dims.bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def _year_in_material(year: int, material: str) -> bool:
    """年份必须能在资料里找到，否则一律当编的扔掉。

    7B 写「黄州生活」会顺手写成 1089 年——他没在黄州待那么久。
    这条规则很笨，但能挡住大部分凭空推出来的年份。
    """
    if not year:
        return True
    y = str(abs(year))
    return y in material or f"前{y}" in material


def _provenance_year(detail: str, material: str) -> int | None:
    """这段话在资料里是哪一年的？用来抓「把 1057 年母亲病故写成 1037 年」这种错位。

    取正文里最长的一段能在资料某行里原样找到的字，再看那一行开头的年份。
    找不到就返回 None，不做判断。
    """
    plain = "".join(ch for ch in (detail or "") if ch.isalnum())
    lines = [ln for ln in (material or "").splitlines() if ln.strip()]
    for n in (14, 12, 10, 8, 6):
        if len(plain) < n:
            continue
        for i in range(0, len(plain) - n + 1):
            seg = plain[i:i + n]
            for ln in lines:
                if seg in "".join(ch for ch in ln if ch.isalnum()):
                    m = re.match(r"\s*(\d{3,4})年", ln)
                    if m:
                        return int(m.group(1))
    return None


def _clean_anecdotes(rows: list[dict[str, Any]], seen_titles: set[str],
                     seen_blobs: list[str], material: str,
                     used_years: set[int]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        title = str(r.get("title") or "").strip()[:16]
        detail = str(r.get("detail") or "").strip()
        if not title or len(detail) < 12:
            continue
        if title in seen_titles:
            continue
        year = r.get("year")
        year = year if isinstance(year, int) else _year_int(year)
        year = year or 0
        if not _year_in_material(year, material):
            continue
        # 正文在资料里其实属于另一年 → 这段是错位的，不要
        prov = _provenance_year(detail, material)
        if prov and year and prov != year:
            continue
        # 正文自己写了年份，和字段对不上 → 也不要
        m = re.search(r"(?<!\d)(\d{3,4})年", detail)
        if m and year and int(m.group(1)) != abs(year):
            continue
        # 同一年只留一件：不这样限，7B 会把 1080、1082 各写五六遍
        if year and year in used_years:
            continue
        blob = title + detail
        if any(_similar(blob, b) > 0.32 for b in seen_blobs):
            continue
        if any(title in b or b[:6] in blob for b in seen_blobs):
            continue
        seen_titles.add(title)
        seen_blobs.append(blob)
        if year:
            used_years.add(year)

        raw_tags = [str(t).strip() for t in (r.get("tags") or []) if str(t).strip()][:3]
        found: set[str] = set()
        # 模型给的 tags 只当参考：7B 会抄示例、会串味，维度以正文里的处境词为准
        for t in raw_tags:
            found.update(dims.normalize_tag(t))
        for d, _ in dims.detect(f"{title} {detail}", top=3):
            found.add(d)
        out.append({
            "year": year,
            "title": title,
            "detail": detail,
            "tags": raw_tags,
            "dims": sorted(found)[:4],
        })
    return out


def build(pid: str, progress: ProgressFn | None = None, force: bool = False,
          key: str = "") -> dict[str, Any]:
    """命令行生成人物包。key 不传时读环境变量 LLM_API_KEY（站点对话不读它）。"""
    def step(pct: int, stage: str, msg: str) -> None:
        if progress:
            progress(pct, stage, msg)

    key = (key or os.getenv("LLM_API_KEY") or "").strip()
    if not key:
        raise BuildError("命令行生成需要 Key：先设置环境变量 LLM_API_KEY 再跑。")

    char = registry.get(pid)
    if not char:
        raise BuildError("名单里没有这个人。")
    if not force and not registry.is_pilot(pid):
        raise BuildError("这一批还没放行，先只跑苏轼。")

    name = char["name"]
    t0 = time.time()

    step(4, "检索", "按优先级找资料：人工卡 > 推荐网址 > 自动搜索…")
    src = sources.collect(char)
    step(12, "检索", f"{src['level']}，可用材料 {src['chars']} 字")
    if not src["material"]:
        raise BuildError("一点资料都没拿到，先不生成——不假装。")

    step(15, "模型", "检查模型配置与接口连通性…")
    llm.ensure_up(key=key)

    seed = methods.seed(name)
    mode, pinned_method = seed if seed else ("开解", None)

    step(18, "观点", f"整理{name}怎么看待得失、生死、人和苦难…")
    profile = llm.chat_json(
        [{"role": "system", "content": SYS},
         {"role": "user", "content": _profile_prompt(char, src["material"], mode, pinned_method)}],
        PROFILE_SCHEMA, temperature=0.62, max_tokens=1200, key=key,
    )
    method = pinned_method or str(profile.get("method") or "").strip()
    if not method:
        raise BuildError("没写出开导方法，生成失败。")

    lo, hi, pivot = _span(char)
    years = _years_in_material(src["material"], lo, hi)

    seen_titles: set[str] = set()
    seen_blobs: list[str] = []
    used_years: set[int] = set()
    anecdotes: list[dict[str, Any]] = []

    def one_call(year_chunk: list[int], note: str, pct: int, tag: str) -> int:
        step(pct, "论据", f"{tag}（{len(year_chunk) or '若干'} 个年份）…")
        before = len(anecdotes)
        titles = [a_["title"] for a_ in anecdotes]
        if year_chunk:
            prompt = _anec_prompt_years(char, src["material"], year_chunk, titles,
                                        sorted(used_years), note)
        else:
            prompt = _anec_prompt(char, src["material"], 10,
                                  "他一生里各个阶段，尽量分散",
                                  titles, sorted(used_years), note)
        try:
            data = llm.chat_json(
                [{"role": "system", "content": SYS},
                 {"role": "user", "content": prompt}],
                ANEC_SCHEMA, temperature=0.78, max_tokens=2000, key=key,
            )
        except Exception as e:  # noqa: BLE001 - 一批失败不该毁掉整张卡
            step(pct, "论据", f"{tag} 没写出来（{e}），继续")
            return 0
        rows = _clean_anecdotes(data.get("anecdotes") or [], seen_titles, seen_blobs,
                                src["material"], used_years)
        anecdotes.extend(rows)
        step(pct, "论据", f"{tag} +{len(rows)} 段，累计 {len(anecdotes)} 段")
        return len(anecdotes) - before

    # 一年一年地问：每组 8 个年份，问完一轮，再把没写出来的年份单独问一遍
    if years:
        chunks = [years[i:i + 8] for i in range(0, len(years), 8)]
        for i, chunk in enumerate(chunks):
            one_call(chunk, "", 20 + int(46 * i / max(1, len(chunks))),
                     f"第 {i + 1}/{len(chunks)} 组年份")
        left = [y for y in years if y not in used_years]
        for i, chunk in enumerate([left[j:j + 10] for j in range(0, len(left), 10)][:2]):
            one_call(chunk, "上一轮这些年份没写，挑你确知有事的补上。",
                     68 + i * 3, "补年份")
    else:
        # 资料里没有年份可用（生卒不详的人），退回按阶段要
        span = "他一生里各个阶段，尽量分散"
        for attempt in range(3):
            if len(anecdotes) >= 24:
                break
            got = one_call([], f"你只写到 {len(anecdotes)} 段，还差一些，接着写，不要重复。",
                           20 + attempt * 15, "按阶段写")
            if got == 0:
                break

    if len(anecdotes) < 8:
        raise BuildError(f"只写到 {len(anecdotes)} 段往事，太少，这张卡不能用。")

    step(78, "名句", "挑他自己的名句…")
    quotes: list[str] = []
    try:
        q = llm.chat_json(
            [{"role": "system", "content": SYS},
             {"role": "user", "content": _quotes_prompt(char, src["material"])}],
            QUOTES_SCHEMA, temperature=0.5, max_tokens=700, key=key,
        )
        for item in q.get("quotes") or []:
            s = str(item).strip().strip("“”\"'")
            if 4 <= len(s) <= 40 and s not in quotes:
                quotes.append(s)
        kept = [s for s in quotes if _quote_verified(s, src["material"], seen_blobs)]
        dropped = len(quotes) - len(kept)
        quotes = kept[:14]
        if dropped:
            step(86, "名句", f"核对后留下 {len(quotes)} 句，{dropped} 句在资料里找不到原文，已丢掉")
    except Exception:  # noqa: BLE001
        quotes = []
    step(88, "名句", f"{len(quotes)} 句")

    world = str(profile.get("worldview") or "").strip()
    voice = profile.get("voice") or {}
    voice = {k: str(voice.get(k) or "").strip() for k in ("diction", "sentence", "habit", "never")}
    greeting = str(profile.get("greeting") or "").strip() or "坐。说说你眼下的事。"

    card = {
        "id": pid,
        "name": name,
        "en": char.get("en", ""),
        "role": char.get("role", ""),
        "color": char.get("color", "#6ea8fe"),
        "mode": mode,
        "method": method,
        "worldview": world,
        "voice": voice,
        "speech": dict(SPEECH_BY_ID.get(pid, DEFAULT_SPEECH)),
        "greeting": greeting,
        "anecdotes": anecdotes,
        "quotes": quotes,
        "source": store.new_source(src["level"], src["complete"], src["urls"], src["note"]),
    }
    card["source"]["material_chars"] = src["chars"]
    card["source"]["anecdote_count"] = len(anecdotes)
    card["source"]["build_seconds"] = round(time.time() - t0, 1)
    card["source"]["quotes_note"] = "名句已按资料核对，只保留能在资料里找到原文的"

    step(95, "落盘", "写进 persona_packs/…")
    path = store.save(card)
    step(100, "完成", f"人物包已就绪（{len(anecdotes)} 段往事，{len(quotes)} 句名句）")
    card["_path"] = path
    return card
