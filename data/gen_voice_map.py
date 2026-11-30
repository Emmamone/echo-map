# -*- coding: utf-8 -*-
"""生成人物音色映射：persona_packs + 调研/候选人优先级.csv → data/voice_map.json

策略（够用版）：
1. 性别：以站内调研表为准（缺的按公开常识补），确保男声/女声不串，优先级最高。
2. 年龄段：优先按人物包年表里的生卒年推算（末条是「去世/崩/卒…」时取跨度），
   年表不完整或跨度异常时用人工定档表；其余默认「中年」。
3. 音色：普通话同性别同年龄段共用一个底嗓（6 个普通话音色按年龄档铺开），
   语速/音高按人物 id 做确定性微调，保证同档内部不完全一样，但不逐人精调。
4. 方言：只在有真实籍贯/出生地背景时使用，且性别必须相符：
   - 东北话 Xiaobei、陕西话 Xiaoni 只有女声，只给东北 / 陕西籍女性；
     同籍男性一律普通话男声，不硬配女声；
   - 粤语（HiuGaai / HiuMaan / WanLung）只给广东、香港背景；
   - 台湾国语（HsiaoChen / HsiaoYu / YunJhe）只给台湾背景；
   - 籍贯不明、有争议、或方言不在现有音色里（四川、上海、河南、闽南、客家等）一律普通话。
5. 每条记录写明：人物 id、姓名、音色标识、性别、年龄档、是否方言及种类、
   籍贯/出生地、定档依据与方言判断依据，便于复核。

运行：python data/gen_voice_map.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKS = os.path.join(ROOT, "persona_packs")
RESEARCH = os.path.join(ROOT, "调研", "候选人优先级.csv")
OUT = os.path.join(ROOT, "data", "voice_map.json")

# (性别, 年龄段) -> (底嗓, 基础语速%, 基础音高Hz)
# 普通话 6 个音色：云希（青年男）、云夏（少年男）、云扬（中年男）、云健（老年男）、
# 晓伊（少女/青年女）、晓晓（中年/老年女）
BASE = {
    ("男", "少年"): ("zh-CN-YunxiaNeural", 6, 6),
    ("男", "青年"): ("zh-CN-YunxiNeural", 2, 3),
    ("男", "中年"): ("zh-CN-YunyangNeural", -4, -4),
    ("男", "老年"): ("zh-CN-YunjianNeural", -14, -8),
    ("女", "少年"): ("zh-CN-XiaoyiNeural", 8, 5),
    ("女", "青年"): ("zh-CN-XiaoyiNeural", 2, 3),
    ("女", "中年"): ("zh-CN-XiaoxiaoNeural", -8, -5),
    ("女", "老年"): ("zh-CN-XiaoxiaoNeural", -15, -8),
}

# 音色中文名，写进映射方便人工核对
LABEL = {
    "zh-CN-XiaoxiaoNeural": "晓晓·普通话女",
    "zh-CN-XiaoyiNeural": "晓伊·普通话女",
    "zh-CN-YunjianNeural": "云健·普通话男",
    "zh-CN-YunxiNeural": "云希·普通话男",
    "zh-CN-YunxiaNeural": "云夏·普通话男",
    "zh-CN-YunyangNeural": "云扬·普通话男",
    "zh-CN-liaoning-XiaobeiNeural": "晓北·东北话女",
    "zh-CN-shaanxi-XiaoniNeural": "晓妮·陕西话女",
    "zh-HK-HiuGaaiNeural": "曉佳·粤语女",
    "zh-HK-HiuMaanNeural": "曉曼·粤语女",
    "zh-HK-WanLungNeural": "雲龍·粤语男",
    "zh-TW-HsiaoChenNeural": "曉臻·台湾国语女",
    "zh-TW-HsiaoYuNeural": "曉雨·台湾国语女",
    "zh-TW-YunJheNeural": "雲哲·台湾国语男",
}

# pid -> (方言种类, 音色, 籍贯/出生地, 方言判断依据)
# 只有籍贯/出生地确实落在该方言区、且性别与音色相符时才写进这里。
DIALECT = {
    "xiao-hong": (
        "东北话", "zh-CN-liaoning-XiaobeiNeural", "黑龙江呼兰（今哈尔滨）",
        "籍贯黑龙江呼兰，属东北；女性，配东北话女声 Xiaobei",
    ),
    "ban-zhao": (
        "陕西话", "zh-CN-shaanxi-XiaoniNeural", "扶风安陵（今陕西咸阳）",
        "籍贯扶风安陵（今陕西咸阳）；女性，配陕西话女声 Xiaoni",
    ),
    "zhan-tianyou": (
        "粤语", "zh-HK-WanLungNeural", "广东南海（今广州）",
        "籍贯广东南海，属粤语区；男性，配粤语男声 WanLung",
    ),
    "liang-qichao": (
        "粤语", "zh-HK-WanLungNeural", "广东新会（今江门）",
        "籍贯广东新会，属粤语区；男性，配粤语男声 WanLung",
    ),
}

# 容易误判、需要写明「为什么不用方言」的人（只用于映射里的说明，不参与分配）
DIALECT_NOTES = {
    "nan-rendong": "籍贯吉林辽源（东北），男性；Xiaobei 是女声，按规则改用普通话男声",
    "su-wu": "籍贯陕西杜陵（今西安），男性；陕西话 Xiaoni 是女声，按规则用普通话男声",
    "sima-qian": "籍贯陕西夏阳（今韩城），男性；按规则用普通话男声",
    "zhangqian": "籍贯陕西城固，男性；按规则用普通话男声",
    "yan-zhenqing": "籍贯京兆万年（今西安），男性；按规则用普通话男声",
    "guo-ziyi": "籍贯华州（今陕西渭南），男性；按规则用普通话男声",
    "li-shimin": "籍贯武功（今陕西咸阳），男性；按规则用普通话男声",
    "ban-gu": "籍贯扶风安陵（今陕西咸阳），男性；按规则用普通话男声",
    "ban-chao": "籍贯扶风安陵（今陕西咸阳），男性；按规则用普通话男声",
    "shangguan-wan-er": "籍贯陕州陕县（今河南三门峡），不属陕西，用普通话",
    "huang-lingyi": "籍贯广西，不在粤语分配范围（仅广东、香港），用普通话",
    "hu-shi": "籍贯安徽绩溪，晚年居台但不作台湾背景，用普通话",
    "zhang-daqian": "籍贯四川内江，晚年居台但不作台湾背景，用普通话",
}

# 调研表没收录的人（性别按公开常识）
SEX_FALLBACK = {"马斯克": "男"}

# 年表推不出来时的人工定档（只补明显不符的，不逐人精调）
AGE_OVERRIDES = {
    # 英年早逝 / 以少年形象流传
    "圣女贞德": ("少年", "19 岁殉难，以少女形象流传"),
    "谢道韫": ("少年", "「咏絮之才」典故出自少女时期"),
    "霍去病": ("少年", "24 岁病逝"),
    "亚历山大": ("青年", "32 岁去世，主要活动在青年"),
    "莫扎特": ("青年", "35 岁去世"),
    "拉斐尔": ("青年", "37 岁去世"),
    "图灵": ("青年", "41 岁去世，主要成就在青年至中年"),
    "伽利略": ("老年", "晚年受审与失明，晚年形象更鲜明"),
    "爱因斯坦": ("老年", "晚年白发形象更广为人知"),
    # 长寿 / 晚年形象鲜明
    "齐白石": ("老年", "93 岁去世，晚年画名最盛"),
    "孙思邈": ("老年", "相传百余岁，医者长者形象"),
    "冰心": ("老年", "99 岁去世，晚年笔耕不辍"),
    "杨绛": ("老年", "105 岁去世"),
    "季羡林": ("老年", "98 岁去世，学界长者形象"),
    "巴金": ("老年", "101 岁去世"),
    "蔡元培": ("老年", "晚年执掌北大，长者形象"),
    "甘地": ("老年", "晚年领导非暴力运动"),
    "特蕾莎修女": ("老年", "87 岁去世，晚年形象"),
    "丘吉尔": ("老年", "90 岁去世，晚年形象"),
    "托尔斯泰": ("老年", "82 岁去世，晚年出走形象"),
    "柏拉图": ("老年", "80 岁去世"),
    "苏格拉底": ("老年", "70 岁受审饮鸩"),
    "武则天": ("老年", "81 岁去世，晚年称帝"),
    "萧伯纳": ("老年", "94 岁去世"),
    "卓别林": ("老年", "88 岁去世"),
    "香奈儿": ("老年", "88 岁去世，晚年复出"),
    "弗里达·卡罗": ("青年", "47 岁去世，主要形象在青年"),
    "海蒂·拉玛": ("中年", "主要活动在中年"),
    "珍妮·古道尔": ("老年", "长期田野研究，晚年公众形象"),
    "南丁格尔": ("中年", "主要活动在中年"),
}

DEATH_KEYS = ("去世", "逝世", "病逝", "崩", "卒", "殉", "就义", "遇害", "葬")


def age_band(years: list[tuple[int, str]]) -> tuple[str, str] | None:
    """按年表首末推算年龄段；末条必须是去世类事件才采信。"""
    if len(years) < 2:
        return None
    first, last = years[0][0], years[-1]
    title = last[1]
    if not any(k in title for k in DEATH_KEYS):
        return None
    span = abs(last[0] - first)
    if not 10 <= span <= 105:
        return None
    band = "少年" if span < 25 else "青年" if span < 45 else "中年" if span < 70 else "老年"
    return band, f"据人物包年表推算约 {span} 岁"


def jitter(pid: str) -> tuple[int, int]:
    """按 id 生成确定性的语速/音高微调：±4%、±2Hz。"""
    h = int(hashlib.sha256(pid.encode("utf-8")).hexdigest()[:8], 16)
    return (h % 5 - 2) * 2, (h // 5 % 5 - 2)


def main() -> None:
    sex_map: dict[str, str] = {}
    if os.path.exists(RESEARCH):
        with open(RESEARCH, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                name = (row.get("人物") or "").strip()
                if name:
                    sex_map[name] = (row.get("性别") or "").strip()

    voices: dict[str, dict] = {}
    problems: list[str] = []
    stats: dict[str, int] = {}
    dialect_rows: list[str] = []
    for pid in sorted(os.listdir(PACKS)):
        path = os.path.join(PACKS, pid, "card.json")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            card = json.load(f)
        name = (card.get("name") or "").strip()
        sex = sex_map.get(name) or SEX_FALLBACK.get(name) or ""
        if sex not in ("男", "女"):
            problems.append(f"{name}({pid}) 缺少性别")
            continue

        years = [(a["year"], str(a.get("title") or ""))
                 for a in (card.get("anecdotes") or [])
                 if isinstance(a.get("year"), int)]
        got = age_band(years)
        if pid in AGE_OVERRIDES or name in AGE_OVERRIDES:
            band, note = AGE_OVERRIDES.get(pid) or AGE_OVERRIDES[name]
            basis = "人工定档：" + note
        elif got:
            band, basis = got
        else:
            band, basis = "中年", "年表无卒年，按主要活动时期默认中年"

        info = DIALECT.get(pid)
        if info:
            dialect, voice, origin, dialect_basis = info
            # 方言音色本身已带口音，语速/音高只做同一嗓底内部的小区分
            rate, pitch = 2, 1
            dialect_rows.append(f"{name}({pid}) {dialect} {LABEL[voice]} ← {dialect_basis}")
        else:
            dialect, origin = "", ""
            voice, rate, pitch = BASE[(sex, band)]
            dialect_basis = DIALECT_NOTES.get(
                pid, "籍贯不属于东北、陕西、广东、香港、台湾等可配方言的区域，默认普通话"
            )

        dr, dp = jitter(pid)
        voices[pid] = {
            "id": pid,
            "name": name,
            "sex": sex,
            "age": band,
            "voice": voice,
            "voice_label": LABEL[voice],
            "rate": f"{rate + dr:+d}%",
            "pitch": f"{pitch + dp:+d}Hz",
            "is_dialect": bool(dialect),
            "dialect": dialect,
            "origin": origin,
            "basis": basis,
            "dialect_basis": dialect_basis,
        }
        stats[f"{sex}{band}"] = stats.get(f"{sex}{band}", 0) + 1

    # 防止误把女声方言分给男性：生成时再校一遍
    for pid, v in voices.items():
        if v["is_dialect"] and (
            ("Xiaobei" in v["voice"] or "Xiaoni" in v["voice"]) and v["sex"] != "女"
        ):
            problems.append(f"{v['name']}({pid}) 男性被分到女声方言")
        if v["is_dialect"] and v["sex"] == "女" and "WanLung" in v["voice"]:
            problems.append(f"{v['name']}({pid}) 女性被分到粤语男声")

    data = {
        "version": 3,
        "note": (
            "性别取站内调研表；年龄段优先按人物包年表生卒推算，缺年份的人工定档，其余默认中年。"
            "普通话按性别+年龄档共用一个底嗓（6 个），语速/音高按 id 微调；"
            "方言只在有真实籍贯/出生地背景且性别相符时分配，其余一律普通话。"
        ),
        "voices": voices,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)

    used: dict[str, int] = {}
    for v in voices.values():
        used[v["voice_label"]] = used.get(v["voice_label"], 0) + 1
    print(f"写入 {OUT}：{len(voices)} 人")
    for k in sorted(stats):
        print(f"  {k}  {stats[k]}")
    print("  方言：", len(dialect_rows), "人")
    for line in dialect_rows:
        print("   -", line)
    print("  音色使用：")
    for k in sorted(used):
        print(f"   {k}: {used[k]}")
    if problems:
        print("问题：")
        for p in problems:
            print("  -", p)


if __name__ == "__main__":
    main()
