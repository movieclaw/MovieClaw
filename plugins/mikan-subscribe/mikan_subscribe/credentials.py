"""115 网盘凭据解析链（只走宿主会话；手动 Cookie 仅是隐藏的兼容路径）。

说明：
- MovieClaw 宿主在 ``data/movieclaw.db`` 的 ``drive_account.credentials`` 列以 ``SecretBox``
  （Fernet，密钥位于环境变量 ``MASTER_KEY`` 或 ``0600`` 权限的 ``data/.secret_key``）加密存放网盘凭据；
- ``runtime = "process"`` 沙箱子进程被宿主有意剥离了环境变量与密钥文件权限，且宿主 ``HOST_OPS``
  目前未向第三方插件开放读取网盘明文凭据的接口（``drives.*`` 只有账号列表、目录展开、登录等）；
- 因此本模块的主路只有宿主：先试宿主凭据回调 ``host_provider``（宿主一旦开放接口，在这里接一条即可，
  解析链不用改）；拿不到就抛 ``CredentialMissingError(code=HOST_CREDENTIAL_UNAVAILABLE)``，
  由投递任务报 ``JobFailed(code="HOST_CREDENTIAL_UNAVAILABLE")``；
- ``settings.cookie_115``（``manual_config``）保留为**隐藏的兼容路径**：仅当设置里显式填了才用，
  网页引导不提它、日志也不催用户去填；插件加密缓存（``cached_host``）是此前从宿主拿到过的凭据，
  排在手动配置之后兜底；
- 全程绝不打印明文 Cookie，日志仅输出凭据来源、掩码摘要与长度。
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
#: 宿主没开放凭据接口时给人看的提示（不引导手填 Cookie）。
MISSING_MESSAGE = "宿主未开放网盘凭据接口"
#: 凭据缺失的机器可读原因，投递任务原样转成 ``JobFailed.code``。
HOST_CREDENTIAL_UNAVAILABLE = "HOST_CREDENTIAL_UNAVAILABLE"

HostCredentialProvider = Callable[[], Awaitable[str | dict[str, str] | None] | str | dict[str, str] | None]


class CredentialMissingError(RuntimeError):
    """宿主（及显式兼容配置）都没给出可用 115 会话。

    ``code`` 供上层直接转成任务失败码；默认就是宿主未开放凭据接口。
    """

    def __init__(
        self,
        message: str = MISSING_MESSAGE,
        *,
        code: str = HOST_CREDENTIAL_UNAVAILABLE,
    ) -> None:
        super().__init__(message)
        self.code = code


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
    """默认宿主凭据探针（扩展点）。

    宿主一旦向 ``process`` 沙箱插件开放「读当前网盘会话」的接口（或网关注入一个能拿到
    Cookie 的提供器），把它接在这里即可：返回 Cookie 字符串、``{UID,CID,SEID,KID}`` 字典，
    或 ``{"cookie": "..."}``；返回 ``None`` 表示不可用。解析链本身不需要改，
    投递任务、轮询、状态接口都走同一个 ``CredentialResolver``。

    MovieClaw v0.52.4 仍未在 ``HOST_OPS`` / SDK 中开放这个接口，所以这里返回 ``None``，
    由 :class:`CredentialResolver` 报 ``HOST_CREDENTIAL_UNAVAILABLE``。
    """
    return None


class CredentialResolver:
    """凭据解析器：宿主会话为主路；手动配置只在显式填写时才用（兼容保留）。"""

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
        except Exception as exc:  # noqa: BLE001 -- 宿主来源失败不能弄崩插件，交给上层报可读错误
            self._log.warning("尝试从宿主读取 115 会话失败：%s", type(exc).__name__)
            return ""
        cookie = normalize_cookie(res)  # type: ignore[arg-type]
        if res and not cookie:
            self._log.warning("宿主返回的 115 凭据缺少 UID/CID/SEID/KID，视为未取到")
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

    def _manual_cookie(self) -> str:
        """隐藏的兼容路径：只有设置里显式填过 ``cookie_115`` 才有值。"""
        raw = self._settings.cookie_115.get_secret_value() if self._settings.cookie_115 else ""
        return normalize_cookie(raw)

    async def resolve(self, *, log_result: bool = True) -> ResolvedCredential:
        """解析 115 会话：宿主优先；宿主不可用时报 ``CredentialMissingError``。

        兼容顺序（后两档都不在网页上引导）：宿主会话 → 显式填过的手动 Cookie → 插件加密缓存。
        """
        # 1. 主路：宿主会话；命中则缓存（下次宿主短暂不可用时还有得用）
        host_cookie = await self._try_host()
        if host_cookie:
            resolved = self._build(host_cookie, "host_drive")
            self._mem_cache = resolved
            await self._write_cache(host_cookie)
            if log_result:
                self._log.info("115 凭据已就绪：source=%s %s", resolved.source, resolved.masked)
            return resolved

        # 2. 兼容：设置里显式填过的手动 Cookie（隐藏路径，不推荐、不提示）
        manual_cookie = self._manual_cookie()
        if manual_cookie:
            resolved = self._build(manual_cookie, "manual_config")
            self._mem_cache = resolved
            if log_result:
                self._log.info("115 凭据已就绪：source=%s %s", resolved.source, resolved.masked)
            return resolved

        # 3. 兜底：此前从宿主拿到并加密缓存的会话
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

    def host_blocked(self) -> bool:
        """宿主没提供会话、也没有任何兼容兜底——界面据此提示宿主未开放接口。"""
        if self._mem_cache is not None:
            return False
        return not self._manual_cookie()

    async def try_resolve(self, *, log_result: bool = False) -> ResolvedCredential | None:
        try:
            return await self.resolve(log_result=log_result)
        except CredentialMissingError:
            return None
