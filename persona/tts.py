# -*- coding: utf-8 -*-
"""云端语音合成（edge-tts 适配层）。

默认关闭：TTS_PROVIDER=none。这时 /api/dialogue/tts 只回一句可读的失败原因，
前端立刻回落到浏览器 speechSynthesis —— 零成本、不依赖外网。

TTS_PROVIDER=edge 时走微软 Edge 的在线神经语音（edge-tts，不需要 Key）：
- 音色按人物取 data/voice_map.json（性别 + 年龄段 + 少量语速/音高微调）；
- 按「人物 + 解析后音色 + 文本」做磁盘缓存，超过容量按最久未用淘汰；
- 同时合成数有上限，排队超时就返回可读失败，由前端回落浏览器；
- 日志和报错只写原因，不写正文。

换其他厂商时实现 _request_audio() 即可（HTTP 适配点保持原样）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import threading
import time

from persona import config


class TtsError(RuntimeError):
    """带可读原因的失败，接口会原样转给前端，由前端决定是否回落。"""


# 单次转发上限：够念一条人物回复即可，避免被拿去刷长文额度
MAX_CHARS = 600

# 缓存目录（已在 .gitignore 里忽略）
CACHE_DIR = os.path.join(config.ROOT, "data", "tts_cache")
VOICE_MAP_PATH = os.path.join(config.ROOT, "data", "voice_map.json")

# 缓存上限与并发控制：都可以用环境变量覆盖，不写死在代码里
CACHE_MAX_BYTES = int(float(os.getenv("TTS_CACHE_MAX_MB") or 256) * 1024 * 1024)
MAX_CONCURRENCY = max(1, int(os.getenv("TTS_MAX_CONCURRENCY") or 3))
QUEUE_WAIT = max(0.0, float(os.getenv("TTS_QUEUE_WAIT") or 5.0))
SYNTH_TIMEOUT = max(1.0, float(os.getenv("TTS_TIMEOUT") or 20.0))

_EDGE_PROVIDERS = ("edge", "edge-tts", "edge_tts")
_SEM = threading.BoundedSemaphore(MAX_CONCURRENCY)
_CACHE_LOCK = threading.Lock()
_MAP_LOCK = threading.Lock()
# 同一句（同一缓存键）在同一时刻只让一个线程合成：重复点击/多人同时点
# 会排队复用同一份结果，也避免 Windows 上两个线程同时 os.replace 同一路径。
_KEY_LOCKS = [threading.Lock() for _ in range(64)]
_MAP_CACHE: dict = {"mtime": -1.0, "voices": {}}


def _provider() -> str:
    config.reload()
    return (config.TTS_PROVIDER or "none").strip().lower()


def _edge_available() -> bool:
    try:
        import edge_tts  # noqa: F401
    except Exception:  # noqa: BLE001 - 缺库/装坏都按不可用处理
        return False
    return True


def status() -> dict:
    """返回可公开的状态，不含任何密钥。"""
    provider = _provider()
    if provider in ("", "none", "off"):
        return {"enabled": False, "provider": "none",
                "reason": "云端语音未启用（TTS_PROVIDER=none），已用浏览器朗读。"}
    if provider in _EDGE_PROVIDERS:
        if not _edge_available():
            return {"enabled": False, "provider": provider,
                    "reason": "缺少 edge-tts 依赖，已用浏览器朗读。"}
        return {"enabled": True, "provider": provider,
                "reason": "", "voices": len(_voice_map()["voices"])}
    if not config.TTS_API_KEY:
        return {"enabled": False, "provider": provider,
                "reason": "云端语音缺 TTS_API_KEY，已用浏览器朗读。"}
    return {"enabled": True, "provider": provider, "reason": ""}


def _voice_map() -> dict:
    """按文件 mtime 惰性加载，改映射不用重启。"""
    global _MAP_CACHE
    try:
        mtime = os.path.getmtime(VOICE_MAP_PATH)
    except OSError:
        return {"voices": {}}
    with _MAP_LOCK:
        if _MAP_CACHE["mtime"] == mtime:
            return _MAP_CACHE
        try:
            with open(VOICE_MAP_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return {"voices": {}}
        _MAP_CACHE = {"mtime": mtime, "voices": data.get("voices") or {}}
        return _MAP_CACHE


def profile_for(persona_id: str) -> dict | None:
    """取人物音色；没有映射就返回 None，宁可回落浏览器也不猜性别。"""
    voices = _voice_map()["voices"]
    row = voices.get(persona_id or "") or {}
    if not row.get("voice"):
        return None
    return {
        "voice": row["voice"],
        "rate": row.get("rate") or "+0%",
        "pitch": row.get("pitch") or "+0Hz",
    }


def dialect_of(persona_id: str) -> str:
    """映射里的方言标识（东北话/陕西话/粤语/台湾国语）；普通话返回空串。

    前端「方言」筛选只认这个值，不在页面里另存名单。
    """
    voices = _voice_map()["voices"]
    row = voices.get(persona_id or "") or {}
    return str(row.get("dialect") or "") if row.get("is_dialect") else ""


def _key_path(text: str, persona_id: str = "") -> str:
    """同一句 + 同一个人物 + 同一个解析后音色算同一个文件。"""
    p = profile_for(persona_id)
    if not p:
        return ""
    raw = "\x00".join((persona_id or "", p["voice"], p["rate"], p["pitch"], text))
    key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return os.path.join(CACHE_DIR, key + ".mp3")


def cached(text: str, persona_id: str = "") -> str | None:
    """已合成过就返回文件路径，免得同一句重复请求。"""
    path = _key_path(text, persona_id)
    if path and os.path.exists(path) and os.path.getsize(path) > 1024:
        try:
            os.utime(path, None)  # 命中即刷新，配合按 mtime 淘汰
        except OSError:
            pass
        return path
    return None


def _key_lock(path: str) -> threading.Lock:
    """按缓存键散列到固定数量的小锁，重复请求互斥又不让锁表无限增长。"""
    idx = int(hashlib.sha256(path.encode("utf-8")).hexdigest()[:8], 16) % len(_KEY_LOCKS)
    return _KEY_LOCKS[idx]


def synthesize(text: str, persona_id: str = "") -> str:
    """返回音频文件路径；失败抛 TtsError（原因可读，不含正文）。"""
    st = status()
    if not st["enabled"]:
        raise TtsError(st["reason"])
    if len(text) > MAX_CHARS:
        raise TtsError(f"这段太长（上限 {MAX_CHARS} 字），已用浏览器朗读。")
    p = profile_for(persona_id)
    if not p:
        # 没配映射就不猜性别，交给浏览器用自己的音色
        raise TtsError("这个人物还没配云端音色，已用浏览器朗读。")
    hit = cached(text, persona_id)
    if hit:
        return hit

    path = _key_path(text, persona_id)
    lock = _key_lock(path)
    if not lock.acquire(timeout=QUEUE_WAIT):
        raise TtsError("当前朗读请求较多，已用浏览器朗读。")
    try:
        # 排队期间别人可能已经合成好：先复查缓存，避免重复调用云端
        hit = cached(text, persona_id)
        if hit:
            return hit
        return _synthesize_locked(text, persona_id, p, path)
    finally:
        lock.release()


def _synthesize_locked(text: str, persona_id: str, p: dict, path: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=CACHE_DIR, suffix=".part")
    os.close(fd)
    acquired = _SEM.acquire(timeout=QUEUE_WAIT)
    if not acquired:
        _cleanup(tmp)
        raise TtsError("当前朗读请求较多，已用浏览器朗读。")
    try:
        provider = _provider()
        if provider in _EDGE_PROVIDERS:
            _edge_save(text, p["voice"], p["rate"], p["pitch"], tmp)
        else:
            audio = _request_audio(text, p["voice"])
            if not audio:
                raise TtsError("云端语音返回了空音频，已用浏览器朗读。")
            with open(tmp, "wb") as fh:
                fh.write(audio)
        if os.path.getsize(tmp) < 1024:
            raise TtsError("语音合成返回了空音频，已用浏览器朗读。")
        try:
            os.replace(tmp, path)
        except OSError:
            # Windows 上目标文件正被 send_file 读取时会拒绝替换；
            # 只要文件已经在那儿且大小正常，直接用现成的
            if not (os.path.exists(path) and os.path.getsize(path) > 1024):
                raise TtsError("语音缓存写入失败，已用浏览器朗读。") from None
        _enforce_cache_limit()
        return path
    finally:
        _cleanup(tmp)
        _SEM.release()


def _cleanup(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _edge_save(text: str, voice: str, rate: str, pitch: str, path: str) -> None:
    """调用 edge-tts 合成到指定文件；超时/断网都转成可读的 TtsError。

    用 stream() 边收边写，比 save() 少一次整段缓冲，实测更快。
    """
    try:
        import edge_tts
    except Exception:  # noqa: BLE001
        raise TtsError("缺少 edge-tts 依赖，已用浏览器朗读。") from None

    async def run() -> None:
        comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
        with open(path, "wb") as fh:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    fh.write(chunk["data"])

    try:
        asyncio.run(asyncio.wait_for(run(), timeout=SYNTH_TIMEOUT))
    except asyncio.TimeoutError:
        raise TtsError("语音合成超时，已用浏览器朗读。") from None
    except Exception:  # noqa: BLE001 - 正文绝不进日志
        raise TtsError("语音合成失败（检查网络），已用浏览器朗读。") from None


def warm_up() -> None:
    """启动时预热一次连接：首个真实请求不必再等 DNS/TLS 冷启动。

    只发一句固定的「你好。」，不涉及任何用户内容；失败就安静跳过。
    """
    if _provider() not in _EDGE_PROVIDERS or not _edge_available():
        return

    def run() -> None:
        p = profile_for("sushi")
        tmp = ""
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=CACHE_DIR, suffix=".warm")
            os.close(fd)
            _edge_save("你好。", p["voice"], p["rate"], p["pitch"], tmp)
        except Exception:  # noqa: BLE001 - 预热失败不影响正常请求
            pass
        finally:
            if tmp:
                _cleanup(tmp)

    threading.Thread(target=run, daemon=True).start()


def _request_audio(text: str, voice: str) -> bytes:
    """其他厂商的 HTTP 适配点（当前未接具体厂商）。"""
    raise TtsError(f"云端语音还没接具体厂商（TTS_PROVIDER={config.TTS_PROVIDER}）。")


def _enforce_cache_limit() -> None:
    """超过上限就按最久未用淘汰，先删到 80%，避免磁盘无限增长。"""
    if CACHE_MAX_BYTES <= 0:
        return
    with _CACHE_LOCK:
        items: list[tuple[float, int, str]] = []
        total = 0
        now = time.time()
        try:
            with os.scandir(CACHE_DIR) as it:
                for entry in it:
                    if entry.name.endswith((".part", ".warm")):
                        # 进程被中断时留下的半成品，过 10 分钟清掉
                        try:
                            if now - entry.stat().st_mtime > 600:
                                os.remove(entry.path)
                        except OSError:
                            pass
                        continue
                    if not entry.name.endswith(".mp3"):
                        continue
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    items.append((st.st_mtime, st.st_size, entry.path))
                    total += st.st_size
        except OSError:
            return
        if total <= CACHE_MAX_BYTES:
            return
        target = int(CACHE_MAX_BYTES * 0.8)
        for _mtime, size, path in sorted(items):
            if total <= target:
                break
            try:
                os.remove(path)
                total -= size
            except OSError:
                pass


def cache_stats() -> dict:
    """给自检/运维用：文件数与占用，不含任何正文。"""
    files = 0
    total = 0
    try:
        with os.scandir(CACHE_DIR) as it:
            for entry in it:
                if entry.name.endswith(".mp3"):
                    try:
                        total += entry.stat().st_size
                        files += 1
                    except OSError:
                        pass
    except OSError:
        pass
    return {"files": files, "bytes": total, "max_bytes": CACHE_MAX_BYTES}
