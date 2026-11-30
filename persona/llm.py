# -*- coding: utf-8 -*-
"""模型传输层：DeepSeek / 任意 OpenAI 兼容接口的 /chat/completions。

对外函数和返回结构跟旧版保持一致：

  - chat()       自由文本（对话）
  - chat_json()  让模型输出 JSON 对象，解析失败会重说一遍
  - is_up()      配置是否完整 + 服务是否可达
  - ensure_up()  生成人物包前检查配置（不再拉起任何本地进程）
  - stop()       历史遗留的空实现，保留名字给旧调用方

密钥只由调用方传进来（对话时是访客自己填的 Key）：这里不读服务器配置，
也不读 .env。异常信息里出现的密钥一律替换成 ***。
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request

from persona import config

log = logging.getLogger("persona.llm")

JSON_NOTE = ("\n\n只输出一个 JSON 对象，不要 markdown 代码块，不要多余的文字。"
             "必须包含这些字段：{fields}。")

# 常见 HTTP 状态码翻成人话，方便页面直接告诉用户卡在哪一步
HTTP_TIPS = {
    400: "请求被拒，多半是模型名或参数不对",
    401: "Key 无效或已过期",
    402: "账户余额不足",
    403: "这个 Key 没有权限",
    404: "接口地址不对（DeepSeek 用 https://api.deepseek.com）",
    422: "参数不被接受",
    429: "请求太频繁，或额度/余额用尽",
    500: "模型服务端出错",
    502: "模型服务端网关出错",
    503: "模型服务暂时不可用",
}


def _config_error(key: str | None = None) -> str | None:
    """配置有问题时返回一句人话，没问题返回 None。

    key 是「这一轮实际要用的 Key」：只有调用方带来的那一把，服务器不兜底。
    """
    config.reload()  # 改了 .env 不用重启，每次现读
    if config.LLM_PROVIDER == "xfyun":
        return ("心声对话模块只走 OpenAI 兼容接口，暂不支持讯飞星火；"
                "请把 .env 里的 LLM_PROVIDER 改成 openai（DeepSeek 属于这一类）。")
    if config.LLM_PROVIDER == "off":
        return "LLM_PROVIDER=off，外部模型被关掉了。"
    if not config.LLM_BASE_URL:
        return "LLM_BASE_URL 是空的：填 https://api.deepseek.com 或你自建服务的地址。"
    if not config.LLM_MODEL:
        return "LLM_MODEL 是空的：填 deepseek-chat。"
    if not key:
        return "还没填 DeepSeek API Key：在「模型设置」里填自己的 Key 再聊。"
    return None


def _auth(key: str) -> str:
    return f"Bearer {key}"


def scrub(text: str, key: str | None = None) -> str:
    """把密钥从任何要给别人看/写日志的文本里抹掉。"""
    out = text
    if key:
        out = out.replace(key, "***")
    return out


def _http_error(code: int, body: str) -> str:
    tip = HTTP_TIPS.get(code, "模型服务返回错误")
    return f"{tip}（HTTP {code}）：{body[:200]}"


def is_up(timeout: float = 3.0, key: str | None = None) -> bool:
    """配置完整且远端可达才算 up；不再看本地进程。"""
    if _config_error(key):
        return False
    base = config.LLM_BASE_URL
    try:
        req = urllib.request.Request(f"{base}/models",
                                     headers={"Authorization": _auth(key)})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def ensure_up(wait: int = 240, key: str | None = None) -> None:
    """生成人物包前的检查：配置齐不齐、连不连得上。

    wait 参数只为兼容旧调用保留，现在已经没有需要等待的本地进程。
    """
    err = _config_error(key)
    if err:
        raise RuntimeError(err)
    if not is_up(timeout=8.0, key=key):
        raise RuntimeError(
            f"连不上 {config.LLM_BASE_URL}：检查网络、LLM_BASE_URL，"
            "以及传进来的 Key 是否有效。"
        )


def stop() -> None:
    """远端接口没有本地进程要停；保留这个函数名，旧调用不用改。"""


def _post(payload: dict, timeout: int = 180, key: str | None = None) -> dict:
    err = _config_error(key)
    if err:
        raise RuntimeError(err)
    base = config.LLM_BASE_URL
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": _auth(key),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = scrub(e.read().decode("utf-8", "ignore")[:300], key)
        log.warning("模型请求失败 HTTP %s base=%s model=%s：%s",
                    e.code, base, config.LLM_MODEL, body[:200])
        raise RuntimeError(_http_error(e.code, body)) from None
    except urllib.error.URLError as e:
        log.warning("连不上模型接口 %s：%s", base, e.reason)
        raise RuntimeError(f"连不上 {base}：{e.reason}") from None
    except json.JSONDecodeError:
        raise RuntimeError("模型返回的不是 JSON。") from None


def _content(data: dict) -> str:
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("模型返回结构不对：没有 choices[0].message.content。") from None
    return text or ""


def chat(messages: list[dict[str, str]], temperature: float = 0.75,
         max_tokens: int = 400, stops: list[str] | None = None,
         key: str | None = None) -> str:
    payload = {
        "model": config.LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "top_p": 0.9,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if stops:
        payload["stop"] = stops
    return _content(_post(payload, key=key)).strip()


def _fields_note(schema: dict) -> str:
    props = schema.get("properties") or {}
    names = [str(k) for k in (schema.get("required") or props.keys()) if k]
    return JSON_NOTE.format(fields="、".join(names) or "（按题目要求）")


def _parse(text: str) -> dict:
    """模型偶尔会包一层 ```json，或在前后多说两句；这里都剥掉再解析。"""
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t).strip()
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            raise
        obj = json.loads(t[i:j + 1])
    if not isinstance(obj, dict):
        raise ValueError("顶层不是 JSON 对象")
    return obj


def chat_json(messages: list[dict[str, str]], schema: dict,
              temperature: float = 0.3, max_tokens: int = 1800,
              retries: int = 2, key: str | None = None) -> dict:
    """DeepSeek 支持的 JSON 输出：response_format=json_object + 提示词点明 JSON。

    解析失败（空内容、被截断、包了代码块）会把「重说一遍」贴到对话末尾再试；
    仍然拿不到合法 JSON 就抛 RuntimeError，交给上层回退。
    """
    msgs = [dict(m) for m in messages]
    note = _fields_note(schema)
    if msgs and msgs[-1].get("role") == "user":
        msgs[-1]["content"] = str(msgs[-1].get("content") or "") + note
    else:
        msgs.append({"role": "user", "content": note.strip()})

    last: Exception | None = None
    attempt = list(msgs)
    for _ in range(max(1, retries)):
        payload = {
            "model": config.LLM_MODEL,
            "messages": attempt,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            "response_format": {"type": "json_object"},
        }
        try:
            return _parse(_content(_post(payload, key=key)))
        except (json.JSONDecodeError, ValueError) as e:
            last = e
            attempt = attempt + [
                {"role": "user",
                 "content": "上一版不是合法 JSON。只输出一个 JSON 对象，不要代码块，不要解释。"},
            ]
    raise RuntimeError(f"模型没给出合法 JSON：{last}")


if __name__ == "__main__":
    import os

    _key = (os.getenv("LLM_API_KEY") or "").strip()
    ensure_up(key=_key)
    print(chat([{"role": "user", "content": "你是谁"}], key=_key))
