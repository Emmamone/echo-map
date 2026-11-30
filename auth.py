# -*- coding: utf-8 -*-
"""管理员账号与登录会话。

账号来源（按优先级）：
1. ADMIN_PASSWORD_HASH 环境变量（推荐生产使用，Werkzeug 哈希串）
2. ADMIN_PASSWORD 环境变量（明文，适合本地演示；部署时注意保密）
3. data/admin_account.json（首次运行使用默认初始密码）

首次运行且未配置环境变量时，使用默认初始密码 `111111111111`：
  - 打印到启动控制台
  - 写入 data/admin_initial_password.txt（修改密码后自动删除）
该默认密码仅用于本地演示，部署到公网前请务必修改。
"""

import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import config
from security import safe_next_url

_TZ = timezone(timedelta(hours=8))
ACCOUNT_FILE = os.path.join(config.DATA_DIR, "admin_account.json")
INITIAL_PASSWORD_FILE = os.path.join(config.DATA_DIR, "admin_initial_password.txt")
# 演示用默认初始密码；生产环境请通过 ADMIN_PASSWORD / ADMIN_PASSWORD_HASH 覆盖
DEFAULT_ADMIN_PASSWORD = "111111111111"

_lock = threading.RLock()
_cached = None
# 预生成一个假哈希：用户名不存在时也做一次同等成本的校验，降低时序侧信道
_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")


def _now():
    return datetime.now(_TZ).strftime("%Y-%m-%d %H:%M")


def _read_file():
    try:
        with open(ACCOUNT_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not data.get("username") or not data.get("password_hash"):
        return None
    return data


def _write_file(account):
    os.makedirs(config.DATA_DIR, exist_ok=True)
    temp_file = ACCOUNT_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(account, file, ensure_ascii=False, indent=2)
    os.replace(temp_file, ACCOUNT_FILE)
    try:
        os.chmod(ACCOUNT_FILE, 0o600)
    except OSError:
        pass


def _write_initial_password(password, username):
    text = (
        "心迹回声 · 初始管理员账号\n"
        f"用户名：{username}\n"
        f"密码：{password}\n"
        f"生成时间：{_now()}\n\n"
        "请登录后立即在后台「账号安全」中修改密码。\n"
        "修改成功后本文件会自动删除；也可以直接删除本文件。\n"
    )
    try:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        with open(INITIAL_PASSWORD_FILE, "w", encoding="utf-8") as file:
            file.write(text)
        try:
            os.chmod(INITIAL_PASSWORD_FILE, 0o600)
        except OSError:
            pass
    except OSError as exc:
        print(f"[auth] 无法写入初始密码文件：{exc}")


def _print_banner(password, username):
    banner = (
        "\n" + "=" * 62 + "\n"
        "  心迹回声 · 已生成管理员账号\n"
        f"  用户名：{username}\n"
        f"  初始密码：{password}\n"
        f"  密码文件：{INITIAL_PASSWORD_FILE}\n"
        "  该默认密码仅用于本地演示，请登录后台后立即修改。\n"
        + "=" * 62 + "\n"
    )
    try:
        print(banner, flush=True)
    except UnicodeEncodeError:
        print("\n[auth] Admin account generated. See data/admin_initial_password.txt\n", flush=True)


def _bootstrap():
    """首次运行：原子创建账号文件，避免多进程同时初始化时互相覆盖。"""
    os.makedirs(config.DATA_DIR, exist_ok=True)
    password = config.ADMIN_PASSWORD or DEFAULT_ADMIN_PASSWORD
    account = {
        "username": config.ADMIN_USERNAME or "admin",
        "password_hash": generate_password_hash(password),
        "created_at": _now(),
        "source": "file",
    }
    try:
        fd = os.open(ACCOUNT_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        # 另一个进程可能正在写入，稍等后重试读取
        for _ in range(20):
            existing = _read_file()
            if existing:
                return existing
            time.sleep(0.05)
        raise RuntimeError("管理员账号文件已存在但内容损坏，请删除 data/admin_account.json 后重启。")
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(account, file, ensure_ascii=False, indent=2)
    _write_initial_password(password, account["username"])
    _print_banner(password, account["username"])
    return account


def password_managed_by_env():
    return bool(config.ADMIN_PASSWORD_HASH or config.ADMIN_PASSWORD)


def get_account():
    """返回当前生效的管理员账号信息。"""
    global _cached
    with _lock:
        if config.ADMIN_PASSWORD_HASH:
            return {
                "username": config.ADMIN_USERNAME or "admin",
                "password_hash": config.ADMIN_PASSWORD_HASH,
                "managed_by_env": True,
                "source": "env",
            }
        if config.ADMIN_PASSWORD:
            return {
                "username": config.ADMIN_USERNAME or "admin",
                "password_hash": "",
                "managed_by_env": True,
                "source": "env",
            }
        if _cached:
            return _cached
        account = _read_file() or _bootstrap()
        account["managed_by_env"] = False
        account.setdefault("source", "file")
        _cached = account
        return account


def ensure_account():
    """应用启动时调用，确保账号已初始化（并尽早打印初始密码）。"""
    return get_account()


def verify_password(username, password):
    """校验用户名与密码；用户名不存在时也执行一次哈希比较，降低时序差异。"""
    account = get_account()
    if not username or not password:
        return False
    if not hmac.compare_digest(str(username).encode("utf-8"), str(account["username"]).encode("utf-8")):
        # 仍执行一次哈希，避免通过响应时间判断用户名是否存在
        try:
            check_password_hash(account.get("password_hash") or _DUMMY_HASH, password)
        except (ValueError, TypeError):
            pass
        return False
    try:
        if config.ADMIN_PASSWORD_HASH:
            return check_password_hash(config.ADMIN_PASSWORD_HASH, password)
        if config.ADMIN_PASSWORD:
            return hmac.compare_digest(str(password).encode("utf-8"), config.ADMIN_PASSWORD.encode("utf-8"))
        return check_password_hash(account["password_hash"], password)
    except (ValueError, TypeError):
        # 环境变量中的哈希串格式错误时，退化为登录失败而不是 500
        return False


def set_password(password, username=None):
    """修改密码并持久化；由环境变量管理时拒绝修改。"""
    global _cached
    if password_managed_by_env():
        raise RuntimeError("管理员密码由环境变量管理，请直接修改 ADMIN_PASSWORD / ADMIN_PASSWORD_HASH。")
    with _lock:
        account = dict(get_account())
        account["username"] = username or account.get("username") or config.ADMIN_USERNAME or "admin"
        account["password_hash"] = generate_password_hash(password)
        account["updated_at"] = _now()
        account["source"] = "file"
        account.pop("managed_by_env", None)
        _write_file(account)
        account["managed_by_env"] = False
        _cached = account
        try:
            os.remove(INITIAL_PASSWORD_FILE)
        except OSError:
            pass
        return account


def login_user(username):
    """登录成功后重置会话，防止会话固定攻击。"""
    session.clear()
    session.permanent = True
    session["admin_user"] = username
    session["admin_login_at"] = _now()
    session["_csrf_token"] = secrets.token_urlsafe(32)


def logout_user():
    session.clear()


def current_admin():
    return session.get("admin_user", "")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_admin():
            target = request.full_path if request.method == "GET" else url_for("admin_page")
            if target.endswith("?"):
                target = target[:-1]
            return redirect(url_for("admin_login", next=safe_next_url(target)))
        return view(*args, **kwargs)

    return wrapped
