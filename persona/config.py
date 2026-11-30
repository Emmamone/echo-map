# -*- coding: utf-8 -*-
"""心声对话模块 · 配置

模型走 OpenAI 兼容接口（默认 DeepSeek），和根目录 config.py 用同一套
LLM_* 环境变量，不另造键名：

    LLM_PROVIDER   'openai'（默认，DeepSeek 属于这一类）/ 'off'
    LLM_BASE_URL   默认 https://api.deepseek.com
    LLM_MODEL      默认 deepseek-chat
    LLM_API_KEY    仅命令行生成人物包时使用；站点对话不读它，
                   访客在 /dialogue 页面「模型设置」里填自己的 Key

云端语音（可选，默认关闭，不配也能用浏览器朗读）：

    TTS_PROVIDER   none（默认）/ edge（edge-tts，联网、无需 Key）
    TTS_BASE_URL   其他厂商接口地址
    TTS_API_KEY    其他厂商 Key，只在服务端读取，绝不下发前端
    TTS_MODEL      模型名
    TTS_VOICE      默认音色（人物没配映射时兜底）
"""

from __future__ import annotations

import os

from dotenv import dotenv_values, load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")

# 人物包落盘目录（生成一次，之后直接读）
PACKS = os.path.join(ROOT, "persona_packs")
# 人工资料卡目录（priority 1；站内既有资料会自动转成资料卡，见 sources.py）
NOTES = os.path.join(ROOT, "persona", "notes")

# 导入时 .env 里的值，用来判断某个变量是不是「系统环境变量给的」：
# 当前值和初值/我们写过的值都不一样，就说明是外部设置的，重新加载时不覆盖。
_INITIAL_ENV = dotenv_values(ENV_PATH)
_APPLIED: dict[str, str] = {
    k: str(v).strip() for k, v in _INITIAL_ENV.items()
    if k.startswith(("LLM_", "XFYUN_", "TTS_")) and v and str(v).strip()
}

load_dotenv(ENV_PATH)


def _read_env() -> None:
    """把当前的 LLM_* / TTS_* 环境变量读进模块变量。"""
    global LLM_PROVIDER, LLM_BASE_URL, LLM_MODEL
    global TTS_PROVIDER, TTS_BASE_URL, TTS_API_KEY, TTS_MODEL, TTS_VOICE
    LLM_PROVIDER = (os.getenv("LLM_PROVIDER") or "openai").strip().lower()
    LLM_BASE_URL = ((os.getenv("LLM_BASE_URL") or "https://api.deepseek.com")
                    .strip().rstrip("/"))
    LLM_MODEL = (os.getenv("LLM_MODEL") or "deepseek-chat").strip()
    TTS_PROVIDER = (os.getenv("TTS_PROVIDER") or "none").strip().lower()
    TTS_BASE_URL = (os.getenv("TTS_BASE_URL") or "").strip().rstrip("/")
    TTS_API_KEY = (os.getenv("TTS_API_KEY") or "").strip()
    TTS_MODEL = (os.getenv("TTS_MODEL") or "").strip()
    TTS_VOICE = (os.getenv("TTS_VOICE") or "").strip()


def reload() -> None:
    """重新读 .env，让改了文件不用重启（系统环境变量优先）。

    页面里填的 Key 不走这里，那份每次请求现读，本来就即时生效。
    """
    for k, v in dotenv_values(ENV_PATH).items():
        if not k.startswith(("LLM_", "XFYUN_", "TTS_")):
            continue
        origin = str(_INITIAL_ENV.get(k) or "").strip()
        current = os.environ.get(k)
        ours = (current is None or current == origin
                or current == _APPLIED.get(k))
        if not ours:
            continue  # 系统环境变量优先，不动它
        if v is None or not str(v).strip():
            os.environ.pop(k, None)
            _APPLIED.pop(k, None)
        else:
            os.environ[k] = str(v).strip()
            _APPLIED[k] = str(v).strip()
    _read_env()


# ---------- 模型（OpenAI 兼容接口，默认 DeepSeek） ----------
_read_env()

# 资料上限（字）。BRIEF 踩坑：中文约 1 字 = 1 token，给多了挤爆上下文。
MATERIAL_BUDGET = 2400
MEMORY_BUDGET = 420

BUILD_VERSION = 1


def ensure_dirs() -> None:
    os.makedirs(PACKS, exist_ok=True)
    os.makedirs(NOTES, exist_ok=True)
