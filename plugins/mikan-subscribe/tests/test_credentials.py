"""115 凭据解析回落链与 Cookie 掩码日志单元测试。"""

from __future__ import annotations

import logging

import pytest
from pydantic import SecretStr

from mikan_subscribe.config import Settings
from mikan_subscribe.credentials import (
    CACHE_KEY,
    MISSING_MESSAGE,
    CredentialMissingError,
    CredentialResolver,
    mask_cookie,
)

from .test_storage import FakePluginStore

HOST_COOKIE_STR = "UID=998877_A1_1700000001; CID=hostcidsecret12345; SEID=hostseidsecret67890; KID=hostkidsecret99999"
MANUAL_COOKIE_STR = "UID=112233_A1_1700000002; CID=manualcidsecret111; SEID=manualseidsecret222; KID=manualkidsecret333"


def test_mask_cookie_never_leaks_secrets() -> None:
    masked = mask_cookie(HOST_COOKIE_STR)
    assert "hostcidsecret12345" not in masked
    assert "hostseidsecret67890" not in masked
    assert "hostkidsecret99999" not in masked
    assert "UID=998***001" in masked
    assert "CID=hos***345" in masked
    assert f"(len={len(HOST_COOKIE_STR)})" in masked


@pytest.mark.asyncio
async def test_resolver_host_hit_caches_and_masks_log(caplog: pytest.LogCaptureFixture) -> None:
    store = FakePluginStore()
    settings = Settings(cookie_115=SecretStr(MANUAL_COOKIE_STR))
    log = logging.getLogger("test-cred-host")

    async def host_ok() -> dict[str, str]:
        return {
            "UID": "998877_A1_1700000001",
            "CID": "hostcidsecret12345",
            "SEID": "hostseidsecret67890",
            "KID": "hostkidsecret99999",
        }

    resolver = CredentialResolver(settings, store, host_provider=host_ok, log=log)
    with caplog.at_level(logging.INFO, logger="test-cred-host"):
        resolved = await resolver.resolve(log_result=True)

    assert resolved.source == "host_drive"
    assert "UID=998877_A1_1700000001" in resolved.cookie
    # 已缓存至插件存储
    assert await store.get(CACHE_KEY) == resolved.cookie
    # 日志不得含任何明文密钥片段
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "source=host_drive" in joined
    assert "hostseidsecret67890" not in joined
    assert "hostcidsecret12345" not in joined


@pytest.mark.asyncio
async def test_resolver_host_error_falls_back_to_manual() -> None:
    store = FakePluginStore()
    settings = Settings(cookie_115=SecretStr(MANUAL_COOKIE_STR))

    async def host_boom() -> str:
        raise RuntimeError("host drive unavailable")

    resolver = CredentialResolver(settings, store, host_provider=host_boom)
    resolved = await resolver.resolve(log_result=True)
    assert resolved.source == "manual_config"
    assert "UID=112233_A1_1700000002" in resolved.cookie


@pytest.mark.asyncio
async def test_resolver_falls_back_to_cached_host_when_manual_empty() -> None:
    store = FakePluginStore()
    await store.set(CACHE_KEY, HOST_COOKIE_STR, secret=True)
    settings = Settings(cookie_115=SecretStr(""))

    async def host_none() -> None:
        return None

    resolver = CredentialResolver(settings, store, host_provider=host_none)
    resolved = await resolver.resolve(log_result=True)
    assert resolved.source == "cached_host"
    assert "UID=998877_A1_1700000001" in resolved.cookie


@pytest.mark.asyncio
async def test_resolver_all_missing_raises_clear_error() -> None:
    store = FakePluginStore()
    settings = Settings(cookie_115=SecretStr(""))

    resolver = CredentialResolver(settings, store)
    with pytest.raises(CredentialMissingError) as exc_info:
        await resolver.resolve(log_result=True)
    assert str(exc_info.value) == MISSING_MESSAGE
    # 机器可读原因：宿主没开放凭据接口，不再引导手填 Cookie
    assert exc_info.value.code == "HOST_CREDENTIAL_UNAVAILABLE"
    assert "手填" not in str(exc_info.value)
    assert resolver.host_blocked() is True


@pytest.mark.asyncio
async def test_resolver_host_only_by_default_never_uses_settings_cookie() -> None:
    """宿主不可用时，空的手动配置不会被「顺手」当成兜底；报告的是宿主未开放接口。"""
    store = FakePluginStore()
    settings = Settings(cookie_115=SecretStr(""))

    async def host_none() -> None:
        return None

    resolver = CredentialResolver(settings, store, host_provider=host_none)
    with pytest.raises(CredentialMissingError) as exc_info:
        await resolver.resolve(log_result=False)
    assert exc_info.value.code == "HOST_CREDENTIAL_UNAVAILABLE"
