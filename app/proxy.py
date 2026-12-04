"""代理环境变量兼容层。

Windows 的代理例外表（ProxyOverride）里常出现 ``[::1]`` 这种带方括号的 IPv6
字面量。``NO_PROXY`` 被 httpx/OpenAI 客户端解析时会把它当成端口分隔符，抛
``Invalid port: ':1]'``，导致 LLM 客户端无法初始化。

这里在进程启动时把这类带方括号的条目从 ``NO_PROXY`` 里摘掉。语义上只影响
「IPv6 环回不走代理」这一条，几乎无副作用；不放宽任何网络访问。
"""

from __future__ import annotations

import os


def _strip_bracketed(entries: str) -> str:
    parts = [p.strip() for p in entries.split(",") if p.strip()]
    keep = [p for p in parts if not (p.startswith("[") and p.endswith("]"))]
    return ",".join(keep)


def normalize_no_proxy() -> None:
    """就地清理 NO_PROXY / no_proxy 里的 ``[ipv6]`` 条目（幂等）。"""
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if not raw:
            continue
        cleaned = _strip_bracketed(raw)
        if cleaned != raw:
            os.environ[key] = cleaned


normalize_no_proxy()
