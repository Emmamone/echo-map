# -*- coding: utf-8 -*-
"""心声对话模块 · 按需生成 + 落盘缓存

    from persona import registry, build, chat, store

    registry.people()           # 177 人名单 + 谁可以下载
    build.build("sushi", step)  # 首次：检索 → 生成 → 落盘
    chat.reply("sushi", "我被裁了")
"""

from persona import config  # noqa: F401  （先加载基础模块，避免循环导入）
from persona import dims, llm, methods, store, sources
from persona import registry, retrieve, build, chat

__all__ = ["build", "chat", "config", "dims", "llm", "methods",
           "registry", "retrieve", "sources", "store"]
