"""115 网盘凭据解析链（宿主机受支持通道 → 手动设置 cookie_115 → 加密缓存兜底）。

说明：
- MovieClaw 宿主在 ``data/movieclaw.db`` 的 ``drive_account.credentials`` 列以 ``SecretBox``
  （Fernet，密钥位于环境变量 ``MASTER_KEY`` 或 ``0600`` 权限的 ``data/.secret_key``）加密存放网盘凭据；
- ``runtime = "process"`` 沙箱子进程被宿主有意剥离了环境变量与密钥文件权限，且宿主 ``HOST_OPS``
  目前未开放第三方插件读取网盘明文凭据的接口（仅开放 ``drives.accounts.list`` / ``drives.accounts.dirs``）；
- 本模块按有序回落链解析凭据：先试受支持的宿主凭据回调（未来宿主开放接口或注入提供器即可零改动接入），
  失败/未开放时回落读取 ``settings.cookie_115``，再回落插件加密缓存；全程绝不打印明文 Cookie，
  日志仅输出凭据来源、掩码摘要与长度。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from .config import Settings
from .pan115 import COOKIE_KEYS, pick_cookies

CredentialSource = Literal["host_drive", "manual_config", "cached_host"]

CACHE_KEY = "cred:115_host_cache"
MISSING_MESSAGE = "宿主未取到 115 会话，请检查网盘账号状态或手动填 Cookie"

HostCredentialProvider = Callable[[], Awaitable[str | dict[str, str] | None] | str | dict[str, str] | None]


class CredentialMissingError(RuntimeError):
    """所有来源均未取到可用 115 Cookie。"""

    def __init__(self, message: str = MISSING_MESSAGE) -> None:
        super().__init__(message)


@dataclass(frozen=True)
class ResolvedCredential:
    """已解析的 115 凭据及其脱敏摘要。"""

    cookie: str
    source: CredentialSource
    masked: str
    length: int


def _mask_val(val: str) -> str:
    clean = (val or "").strip()
    if len(clean) <= 6:
        return "***"
    return f"{clean[:3]}***{clean[-3:]}"


def mask_cookie(cookie: str) -> str:
    """生成不可逆的 Cookie 脱敏摘要，确保明文永不进入日志。"""
    raw = (cookie or "").strip()
    if not raw:
        return "<empty>"
    picked = pick_cookies(raw)
    if picked:
        parts = [f"{k}={_mask_val(picked[k])}" for k in COOKIE_KEYS if k in picked]
        return f"{'; '.join(parts)} (len={len(raw)})"
    return f"*** (len={len(raw)})"


def normalize_cookie(raw: str | dict[str, str] | None) -> str:
    """将 Cookie 字符串或字典规整为包含完整 UID/CID/SEID/KID 的标准头；不完整返回空串。"""
    if raw is None:
        return ""
    if isinstance(raw, dict):
        # 兼容 {"cookie": "UID=...; ..."} 或 {"UID": ..., "CID": ..., "SEID": ..., "KID": ...}
        if isinstance(raw.get("cookie"), str) and raw["cookie"].strip():
            header = raw["cookie"].strip()
        elif isinstance(raw.get("cookies"), str) and raw["cookies"].strip():
            header = raw["cookies"].strip()
        else:
            pairs = [f"{k}={v}" for k, v in raw.items() if str(v or "").strip()]
            header = "; ".join(pairs)
    else:
        header = str(raw).strip()

    picked = pick_cookies(header)
    if not all(picked.get(k) for k in COOKIE_KEYS):
        return ""
    return "; ".join(f"{k}={picked[k]}" for k in COOKIE_KEYS)


async def default_host_provider() -> str | None:
    """默认宿主凭据探针。

    MovieClaw v0.52.4 尚未在 ``HOST_OPS`` / SDK 中向 ``process`` 沙箱插件开放
    网盘明文 Cookie 读取接口；此处返回 ``None`` 并交由后续回落链处理，
    待宿主提供正式授权接口后可直接在此对接。
    """
    return None


class CredentialResolver:
    """有序凭据解析器：宿主通道 → 手动设置 cookie_115 → 加密缓存兜底。"""

    def __init__(
        self,
        settings: Settings,
        store: Any | None = None,
        *,
        host_provider: HostCredentialProvider | None = None,
        log: logging.Logger | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._host_provider = host_provider or default_host_provider
        self._log = log or logging.getLogger(__name__)
        self._mem_cache: ResolvedCredential | None = None

    def _build(self, cookie: str, source: CredentialSource) -> ResolvedCredential:
        return ResolvedCredential(
            cookie=cookie,
            source=source,
            masked=mask_cookie(cookie),
            length=len(cookie),
        )

    async def _try_host(self) -> str:
        try:
            res = self._host_provider()
            if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
                res = await res  # type: ignore[misc]
        except Exception as exc:  # noqa: BLE001 -- 宿主来源失败须回落，不阻断手动凭据
            self._log.warning("尝试从宿主读取 115 会话失败（%s），将回落手动 Cookie", type(exc).__name__)
            return ""
        cookie = normalize_cookie(res)  # type: ignore[arg-type]
        if res and not cookie:
            self._log.warning("宿主返回的 115 凭据缺少 UID/CID/SEID/KID，将回落手动 Cookie")
        return cookie

    async def _write_cache(self, cookie: str) -> None:
        if self._store is None:
            return
        try:
            await self._store.set(CACHE_KEY, cookie, secret=True)
        except Exception:  # noqa: BLE001
            self._log.warning("缓存 115 凭据到插件加密存储失败（不影响本次使用）")

    async def _read_cache(self) -> str:
        if self._store is None:
            return ""
        try:
            cached = await self._store.get(CACHE_KEY, default="")
        except Exception:  # noqa: BLE001
            return ""
        return normalize_cookie(cached)

    async def resolve(self, *, log_result: bool = True) -> ResolvedCredential:
        """按优先级解析 115 Cookie，全部缺失时抛 ``CredentialMissingError``。"""
        # 1. 优先尝试宿主受支持来源；命中则缓存
        host_cookie = await self._try_host()
        if host_cookie:
            resolved = self._build(host_cookie, "host_drive")
            self._mem_cache = resolved
            await self._write_cache(host_cookie)
            if log_result:
                self._log.info("115 凭据已就绪：source=%s %s", resolved.source, resolved.masked)
            return resolved

        # 2. 回落手动填写的 settings.cookie_115
        manual_raw = self._settings.cookie_115.get_secret_value() if self._settings.cookie_115 else ""
        manual_cookie = normalize_cookie(manual_raw)
        if manual_cookie:
            resolved = self._build(manual_cookie, "manual_config")
            self._mem_cache = resolved
            if log_result:
                self._log.info("115 凭据已就绪：source=%s %s", resolved.source, resolved.masked)
            return resolved

        # 3. 回落此前从宿主导入并加密缓存的凭据
        cached_cookie = await self._read_cache()
        if cached_cookie:
            resolved = self._build(cached_cookie, "cached_host")
            self._mem_cache = resolved
            if log_result:
                self._log.info("115 凭据已就绪：source=%s %s", resolved.source, resolved.masked)
            return resolved

        if self._mem_cache is not None and self._mem_cache.source == "host_drive":
            return self._mem_cache

        if log_result:
            self._log.warning("115 凭据解析失败：%s", MISSING_MESSAGE)
        raise CredentialMissingError(MISSING_MESSAGE)

    async def try_resolve(self, *, log_result: bool = False) -> ResolvedCredential | None:
        try:
            return await self.resolve(log_result=log_result)
        except CredentialMissingError:
            return None
