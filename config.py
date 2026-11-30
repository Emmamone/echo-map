# -*- coding: utf-8 -*-
"""心迹回声 · 运行配置

所有密钥都从这里读取。可在 demo/.env 中配置，也可使用系统环境变量。
.env 已加入 Git 忽略，不要把真实密钥写进模板、JavaScript 或提交到版本库。

没有配置任何 LLM 密钥时，对话引擎会自动回退到内置的「脚本引擎」，
演示依旧可用；配置后「心声对话」即可调用真实大模型，回答任意问题。
"""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, ".env"))
except Exception:
    # python-dotenv 未安装时跳过（环境变量直接读系统环境即可）
    pass


def _env_text(name, default=""):
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def _env_int(name, default):
    try:
        return int(str(os.getenv(name, default)).strip())
    except (TypeError, ValueError):
        return default


def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}

# ---------- 大模型（心声对话的"大脑"） ----------
# provider: 'openai'（兼容通义/DeepSeek/Moonshot/本地Ollama等OpenAI格式接口）
#           'xfyun'（讯飞星火，参考城市记忆案例的接入方式）
#           'off'  （强制只用脚本引擎，不调用任何外部模型）
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")          # 仅命令行生成人物包用；心声对话只认访客自己的 Key
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

# 讯飞星火专用（provider='xfyun' 时生效）
XFYUN_APPID = os.getenv("XFYUN_APPID", "")
XFYUN_API_KEY = os.getenv("XFYUN_API_KEY", "")
XFYUN_API_SECRET = os.getenv("XFYUN_API_SECRET", "")

# ---------- 高德地图 JS API 2.0 ----------
# 申请地址：https://lbs.amap.com/  （选择 Web端 JS API）
# 新申请的 Key 通常需要同时配置安全密钥；均从本地环境变量读取。
AMAP_KEY = os.getenv("AMAP_KEY", "")
AMAP_SECURITY_CODE = os.getenv("AMAP_SECURITY_CODE", "")


def llm_enabled() -> bool:
    """是否配置了可用的 LLM。"""
    if LLM_PROVIDER == "off":
        return False
    if LLM_PROVIDER == "xfyun":
        return bool(XFYUN_APPID and XFYUN_API_KEY and XFYUN_API_SECRET)
    return bool(LLM_API_KEY)


# ---------- 站点与数据 ----------
# DATA_DIR 建议在部署时指向持久化磁盘（例如 /var/data），否则重新部署可能丢投稿。
DATA_DIR = os.path.abspath(_env_text("DATA_DIR", os.path.join(BASE_DIR, "data")))
SECRET_KEY = _env_text("SECRET_KEY", "")
SITE_BASE_URL = _env_text("SITE_BASE_URL", "").rstrip("/")
DEBUG = _env_bool("FLASK_DEBUG", False)

# ---------- 管理员账号 ----------
# 优先级：ADMIN_PASSWORD_HASH > ADMIN_PASSWORD > data/admin_account.json（首次运行自动生成）
ADMIN_USERNAME = _env_text("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")  # 保留原样，不 strip
ADMIN_PASSWORD_HASH = _env_text("ADMIN_PASSWORD_HASH", "")
ADMIN_SESSION_HOURS = max(1, _env_int("ADMIN_SESSION_HOURS", 2))
SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)
TRUST_PROXY = _env_bool("TRUST_PROXY", False)

# ---------- 投稿限制 ----------
SUBMISSIONS_PER_HOUR = max(1, _env_int("SUBMISSIONS_PER_HOUR", 5))
MAX_CONTENT_LENGTH = max(64 * 1024, _env_int("MAX_CONTENT_LENGTH", 2 * 1024 * 1024))

# ---------- 新投稿邮件提醒（可选） ----------
SMTP_HOST = _env_text("SMTP_HOST", "")
SMTP_PORT = _env_int("SMTP_PORT", 465)
SMTP_SSL = _env_bool("SMTP_SSL", True)
SMTP_STARTTLS = _env_bool("SMTP_STARTTLS", False)
SMTP_USER = _env_text("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
MAIL_FROM = _env_text("MAIL_FROM", "")
NOTIFY_EMAIL = _env_text("NOTIFY_EMAIL", "")
