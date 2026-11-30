# -*- coding: utf-8 -*-
"""安全基础设施：会话密钥、CSRF、客户端 IP 指纹与登录限流。

不依赖 Flask-WTF / Flask-Login，全部使用 Flask 自带能力与标准库，
方便单文件部署，也便于在课程答辩时解释每一处安全设计。
"""

import hashlib
import hmac
import os
import secrets
import threading
import time
from urllib.parse import urlparse

from flask import request, session

import config


# ---------- 会话密钥 ----------
_secret_lock = threading.Lock()
_cached_secret = None


def load_secret_key():
    """优先使用环境变量；否则在 DATA_DIR 持久化一个随机密钥。

    持久化很重要：否则每次重启都会让管理员登录会话失效。
    若数据目录不可写，则退化为进程内随机密钥并给出提示。
    """
    global _cached_secret
    if config.SECRET_KEY:
        return config.SECRET_KEY
    if _cached_secret:
        return _cached_secret

    with _secret_lock:
        if _cached_secret:
            return _cached_secret
        path = os.path.join(config.DATA_DIR, "secret_key")
        try:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                # 另一个 worker 可能刚创建文件但还没写完，短暂重试
                for _ in range(50):
                    try:
                        with open(path, "r", encoding="ascii") as file:
                            key = file.read().strip()
                    except OSError:
                        key = ""
                    if len(key) >= 32:
                        _cached_secret = key
                        return key
                    time.sleep(0.02)
                print("[security] SECRET_KEY 文件为空或损坏，将使用临时密钥（多进程部署会不一致）。")
                _cached_secret = secrets.token_hex(32)
                return _cached_secret
            with os.fdopen(fd, "w", encoding="ascii") as file:
                key = secrets.token_hex(32)
                file.write(key)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            _cached_secret = key
            return key
        except OSError as exc:
            print(f"[security] 无法持久化 SECRET_KEY，将使用临时密钥：{exc}")
            _cached_secret = secrets.token_hex(32)
            return _cached_secret


# ---------- CSRF ----------
def csrf_token():
    """取得（必要时生成）当前会话的 CSRF Token。"""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf():
    """校验表单字段或 X-CSRF-Token 请求头。"""
    expected = str(session.get("_csrf_token", ""))
    supplied = str(request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", ""))
    if not expected or not supplied:
        return False
    return hmac.compare_digest(expected, supplied)


# ---------- 客户端标识 ----------
def client_ip():
    """取得真实客户端 IP。

    生产环境若位于 Nginx / Render / Railway 等反向代理之后，
    请在环境变量中设置 TRUST_PROXY=1，让 ProxyFix 还原真实 IP。
    """
    return (request.remote_addr or "").strip() or "unknown"


def hash_ip(ip):
    """只保存加盐哈希，避免在数据库里留下访客明文 IP。"""
    salt = load_secret_key()
    return hashlib.sha256(f"{salt}:{ip}".encode("utf-8")).hexdigest()[:20]


def safe_next_url(raw):
    """只允许站内相对路径，防止登录后的开放重定向。"""
    if not raw:
        return ""
    raw = raw.strip()
    if not raw.startswith("/") or raw.startswith("//"):
        return ""
    if "\\" in raw or any(ord(char) < 32 for char in raw):
        return ""
    parsed = urlparse(raw)
    if parsed.scheme or parsed.netloc:
        return ""
    return raw


# ---------- 登录失败限流 ----------
class LoginLimiter:
    """按 IP 记录登录失败次数，超过阈值后短时间内直接拒绝。

    说明：限流状态保存在进程内存中。单进程部署（waitress）完全有效；
    多 worker 时每个 worker 各自计数，仍能显著提高暴力破解成本。
    """

    def __init__(self, max_failures=5, window_seconds=600):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._events = {}
        self._lock = threading.Lock()

    def _prune(self, key, now):
        events = [stamp for stamp in self._events.get(key, []) if now - stamp < self.window_seconds]
        if events:
            self._events[key] = events
        else:
            self._events.pop(key, None)
        return events

    def allow(self, key):
        """返回 (是否允许, 需要等待的秒数)。"""
        now = time.monotonic()
        with self._lock:
            events = self._prune(key, now)
            if len(events) >= self.max_failures:
                retry_after = int(self.window_seconds - (now - events[0])) + 1
                return False, max(1, retry_after)
            return True, 0

    def fail(self, key):
        now = time.monotonic()
        with self._lock:
            self._prune(key, now)
            self._events.setdefault(key, []).append(now)

    def reset(self, key):
        with self._lock:
            self._events.pop(key, None)
