"""浏览器扩展同步接口的端到端测试。

覆盖：令牌生成/回显/重置/撤销、插件侧接口的令牌鉴权、按域名推送 Cookie 后的
站点识别与状态流转、不支持 cookie 的站点与未知域名的错误处理。验证流程用"假验证"
替换，避免真实网络请求，使状态可确定性断言。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import movieclaw_api.api.routes.extension as ext_routes
from movieclaw_api.core.config import get_settings
from movieclaw_api.settings.store import reset_setting_store
from movieclaw_db.crypto import reset_secret_box
from movieclaw_db.engine import get_database
from movieclaw_db.models.site_credential import ConfigStatus
from movieclaw_db.repositories.credential_repo import CredentialRepository


async def _fake_verify_site(site_id: str) -> None:
    """假验证：一律判为成功（ACTIVE），聚焦于推送链路本身。"""
    async with get_database().session() as session:
        await CredentialRepository(session).update_status(site_id, ConfigStatus.ACTIVE)


@pytest.fixture
def client(tmp_path, monkeypatch):
    # 每个测试用独立临时 SQLite 库与独立密钥文件，保证隔离
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    # 本套测试不涉及定时任务；关掉调度器，避免其进程内单例跨用例/事件循环残留，
    # 干扰后续基于 asyncio 的测试（如访问日志断言）。
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    # 配置存储/加密器是模块级单例，且 lifespan 关闭时不会重置。用例间必须手动重置，
    # 否则上个测试缓存的令牌会串到下个测试（不同临时库）。
    reset_setting_store()
    reset_secret_box()

    # 用假验证替换真实网络验证
    monkeypatch.setattr(ext_routes, "verify_site", _fake_verify_site)

    from movieclaw_api.api.deps import require_login
    from movieclaw_api.app import create_app
    from movieclaw_api.services.auth import Principal

    app = create_app()
    # 令牌管理接口（Web 后台侧）需要管理员登录，这里用依赖覆盖绕过；
    # 插件侧接口的 sync token 鉴权不受影响，仍按真实逻辑测试。
    app.dependency_overrides[require_login] = lambda: Principal(kind="admin", name="tester")
    with TestClient(app) as c:  # with 块内触发 lifespan：建库、迁移、初始化配置内核
        yield c

    reset_setting_store()
    reset_secret_box()
    get_settings.cache_clear()


def _new_token(client: TestClient) -> str:
    return client.post("/api/v1/extension/token").json()["data"]["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 令牌管理
# ---------------------------------------------------------------------------


def test_token_starts_disabled_then_generate_and_reveal(client: TestClient) -> None:
    # 初始未启用
    d = client.get("/api/v1/extension/token").json()["data"]
    assert d["enabled"] is False
    assert d["token"] is None

    # 生成后启用，且能回显供复制
    gen = client.post("/api/v1/extension/token").json()["data"]
    assert gen["enabled"] is True
    assert gen["token"]
    assert gen["created_at"]

    # 再次查看应回显同一个令牌
    again = client.get("/api/v1/extension/token").json()["data"]
    assert again["token"] == gen["token"]


def test_regenerate_invalidates_old_token(client: TestClient) -> None:
    t1 = _new_token(client)
    t2 = _new_token(client)
    assert t1 != t2
    # 旧令牌立即失效
    assert client.get("/api/v1/extension/ping", headers=_auth(t1)).status_code == 401
    # 新令牌可用
    assert client.get("/api/v1/extension/ping", headers=_auth(t2)).status_code == 200


def test_revoke_disables_sync(client: TestClient) -> None:
    token = _new_token(client)
    assert client.delete("/api/v1/extension/token").status_code == 200
    assert client.get("/api/v1/extension/token").json()["data"]["enabled"] is False
    # 撤销后原令牌不再有效
    assert client.get("/api/v1/extension/ping", headers=_auth(token)).status_code == 401


# ---------------------------------------------------------------------------
# 令牌鉴权
# ---------------------------------------------------------------------------


def test_ping_requires_token(client: TestClient) -> None:
    _new_token(client)
    # 不带令牌 → 401
    r = client.get("/api/v1/extension/ping")
    assert r.status_code == 401
    assert r.json()["code"] == "UNAUTHORIZED"


def test_ping_rejects_wrong_token(client: TestClient) -> None:
    _new_token(client)
    r = client.get("/api/v1/extension/ping", headers=_auth("obviously-wrong"))
    assert r.status_code == 401


def test_sync_disabled_rejects_even_with_any_token(client: TestClient) -> None:
    # 从未生成令牌时，任何请求都应被拒（提示先去后台生成）
    r = client.get("/api/v1/extension/ping", headers=_auth("anything"))
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# 支持 Cookie 的站点列表
# ---------------------------------------------------------------------------


def test_list_cookie_sites_excludes_apikey_only(client: TestClient) -> None:
    token = _new_token(client)
    data = client.get("/api/v1/extension/sites", headers=_auth(token)).json()["data"]
    by_id = {x["site_id"]: x for x in data}
    # nexusphp 站点支持 cookie；M-Team 仅 API-Key，应被排除
    assert {"ttg", "chdbits", "ssd"} <= set(by_id)
    assert "mteam" not in by_id
    # 每个站点带匹配域名，供插件比对当前标签页
    assert by_id["ttg"]["domain"] == "totheglory.im"
    assert by_id["ttg"]["configured"] is False


# ---------------------------------------------------------------------------
# 推送 Cookie
# ---------------------------------------------------------------------------


def test_push_cookie_configures_and_verifies(client: TestClient) -> None:
    token = _new_token(client)
    r = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=abc; c_secure_pass=xyz"},
    )
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["site_id"] == "ttg"
    assert data["display_name"]
    # 推送后同步占位为 verifying
    assert data["status"] == "verifying"

    # 后台假验证跑完后站点转 active、可用（复用现有站点接口观察）
    d = client.get("/api/v1/sites/ttg").json()["data"]
    assert d["status"] == "active"
    assert d["usable"] is True

    # 插件侧站点列表也应反映"已配置且可用"
    sites = client.get("/api/v1/extension/sites", headers=_auth(token)).json()["data"]
    ttg = next(x for x in sites if x["site_id"] == "ttg")
    assert ttg["configured"] is True
    assert ttg["usable"] is True


def test_push_matches_by_registrable_domain(client: TestClient) -> None:
    """子域名也应归并到同一可注册域名并命中站点。"""
    token = _new_token(client)
    r = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "www.totheglory.im", "cookie": "c=1"},
    )
    assert r.status_code == 200
    assert r.json()["data"]["site_id"] == "ttg"


def test_push_unknown_domain_returns_404(client: TestClient) -> None:
    token = _new_token(client)
    r = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "no-such-site.example", "cookie": "c=1"},
    )
    assert r.status_code == 404


def test_push_to_apikey_only_site_returns_400(client: TestClient) -> None:
    """域名能命中 M-Team，但它只支持 API-Key，cookie 推送应被拒（400）。"""
    token = _new_token(client)
    r = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "kp.m-team.cc", "cookie": "c=1"},
    )
    assert r.status_code == 400
    assert r.json()["code"] == "BAD_REQUEST"


def test_push_requires_token(client: TestClient) -> None:
    _new_token(client)
    r = client.post(
        "/api/v1/extension/cookies",
        json={"domain": "totheglory.im", "cookie": "c=1"},
    )
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# 推送 Cookie 不得改动站点的启用开关（停用是用户在后台的明确意图）
# ---------------------------------------------------------------------------


def _record_verify(monkeypatch) -> list[str]:
    """把假验证换成"记录 + 判成功"，返回被排队验证的 site_id 列表。"""
    calls: list[str] = []

    async def _recording_verify(site_id: str) -> None:
        calls.append(site_id)
        await _fake_verify_site(site_id)

    monkeypatch.setattr(ext_routes, "verify_site", _recording_verify)
    return calls


def _load_row(client: TestClient, site_id: str):
    """在 app 的事件循环里直接读库，返回凭据行（含密文字段，按需解密）。"""

    async def _load():
        async with get_database().session() as session:
            return await CredentialRepository(session).get_by_site(site_id)

    return client.portal.call(_load)


def test_push_to_disabled_site_keeps_disabled_and_skips_verify(
    client: TestClient, monkeypatch
) -> None:
    """已停用的站点：扩展推送只更新 Cookie，不重新启用、不重置状态、不触发验证。"""
    token = _new_token(client)
    calls = _record_verify(monkeypatch)
    # 先正常推送一次，假验证后为 active
    client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=abc; c_secure_pass=old"},
    )
    assert client.get("/api/v1/sites/ttg").json()["data"]["status"] == "active"
    # 用户在后台停用该站点
    d = client.patch("/api/v1/sites/ttg/status", json={"enabled": False}).json()["data"]
    assert d["enabled"] is False
    calls.clear()

    # 扩展自动同步再次推送新 Cookie
    r = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=abc; c_secure_pass=new"},
    )
    assert r.status_code == 200

    d = client.get("/api/v1/sites/ttg").json()["data"]
    assert d["enabled"] is False  # 仍为停用
    assert d["status"] == "active"  # 保持推送前状态，未被重置为 pending
    assert calls == []  # 停用站点不排队验证
    # Cookie 已更新为新值
    row = _load_row(client, "ttg")
    assert CredentialRepository.decrypted_cookie(row) == "c_secure_uid=abc; c_secure_pass=new"


def test_push_to_enabled_site_keeps_enabled_and_reverifies(
    client: TestClient, monkeypatch
) -> None:
    """已启用的站点：推送行为不变 —— 保持启用、占位 verifying、排队验证。"""
    token = _new_token(client)
    calls = _record_verify(monkeypatch)
    client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=abc; c_secure_pass=old"},
    )
    calls.clear()

    r = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=abc; c_secure_pass=new"},
    )
    assert r.status_code == 200
    assert r.json()["data"]["status"] == "verifying"
    assert calls == ["ttg"]

    d = client.get("/api/v1/sites/ttg").json()["data"]
    assert d["enabled"] is True
    assert d["status"] == "active"
    row = _load_row(client, "ttg")
    assert CredentialRepository.decrypted_cookie(row) == "c_secure_uid=abc; c_secure_pass=new"


def test_push_to_new_site_creates_enabled(client: TestClient, monkeypatch) -> None:
    """首次推送的新站点：创建并默认启用，排队验证。"""
    token = _new_token(client)
    calls = _record_verify(monkeypatch)
    assert client.get("/api/v1/sites/ttg").status_code == 404

    r = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=abc; c_secure_pass=xyz"},
    )
    assert r.status_code == 200
    assert calls == ["ttg"]
    d = client.get("/api/v1/sites/ttg").json()["data"]
    assert d["enabled"] is True
    assert d["status"] == "active"


# ---------------------------------------------------------------------------
# 端到端回归：后台验证遭遇 QueuePool TimeoutError 后不卡死 VERIFYING（Issue #1434）
# ---------------------------------------------------------------------------


def test_push_cookie_recovers_after_verification_db_timeouts(
    client: TestClient, monkeypatch
) -> None:
    """模拟扩展推送 Cookie 时后台验证在「读凭据」与「写回结论」阶段遇到数据库连接池超时：

    1. 首次推送的后台验证在读凭据阶段抛 TimeoutError → 接口 200、站点落为 failed 并记
       last_error（绝非永久 verifying）；
    2. 扩展后续重推同一站点不再被 409 拒绝，正常验证通过转为 active；
    3. 再次推送时后台验证在写回结论阶段首抛 TimeoutError、重试后恢复 → 站点落为 failed
       并记 last_error，随后手动删除站点配置不再 409。
    """
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from sqlalchemy.exc import TimeoutError as SATimeoutError

    import movieclaw_api.services.verification as verification

    token = _new_token(client)
    profile = SimpleNamespace(
        user_id="10086",
        username="tester",
        user_class="User",
        uploaded_bytes=0,
        downloaded_bytes=0,
        ratio=1.0,
        bonus=0.0,
        seeding_count=0,
        leeching_count=0,
        avatar_url=None,
        join_date=None,
    )
    fake_site = SimpleNamespace(
        authenticate=AsyncMock(return_value=SimpleNamespace(success=True, message=None)),
        get_user_profile=AsyncMock(return_value=profile),
        client=SimpleNamespace(close=AsyncMock()),
    )

    async def _fake_create_site(site_id, **kwargs):
        return fake_site

    pool_timeout = SATimeoutError(
        "QueuePool limit of size 5 overflow 10 reached, connection timed out, timeout 30.00"
    )
    real_db = get_database()
    # 控制 verify_site 内部 db.session() 哪些调用抛超时：
    # 推送 1（读超时）：call 1 抛超时，call 2 写回 FAILED 成功；
    # 推送 2（正常重推）：call 3 读凭据成功，call 4 写回 ACTIVE 成功；
    # 推送 3（写超时）：call 5 读凭据成功，call 6 主写回抛超时，call 7 兜底重试写回 FAILED 成功。
    fail_on_calls = {1, 6}
    verify_session_calls = 0

    class _VerifyDbProxy:
        def session(self):
            nonlocal verify_session_calls
            verify_session_calls += 1
            if verify_session_calls in fail_on_calls:

                class _FailingSession:
                    async def __aenter__(self):
                        raise pool_timeout

                    async def __aexit__(self, exc_type, exc_val, exc_tb):
                        return False

                return _FailingSession()
            return real_db.session()

    monkeypatch.setattr(ext_routes, "verify_site", verification.verify_site)
    monkeypatch.setattr(verification, "get_database", lambda: _VerifyDbProxy())
    monkeypatch.setattr(verification, "_PERSIST_RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(verification, "build_auth_provider", lambda cred: None)
    monkeypatch.setattr(verification, "create_site", _fake_create_site)

    # 1. 首次推送：读凭据阶段抛 TimeoutError → 不再 500、站点落为 failed 而非永久 verifying
    r1 = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=1; c_secure_pass=a"},
    )
    assert r1.status_code == 200
    site1 = client.get("/api/v1/sites/ttg").json()["data"]
    assert site1["status"] == "failed"
    assert site1["last_error"] and "TimeoutError" in site1["last_error"]

    # 2. 扩展再次重推：不再 409，恢复为 active
    r2 = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=1; c_secure_pass=b"},
    )
    assert r2.status_code == 200
    site2 = client.get("/api/v1/sites/ttg").json()["data"]
    assert site2["status"] == "active"
    assert site2["last_error"] is None

    # 3. 第三次推送：写回结论阶段首抛 TimeoutError，兜底重试落为 failed，后续可正常删除（非 409）
    r3 = client.post(
        "/api/v1/extension/cookies",
        headers=_auth(token),
        json={"domain": "totheglory.im", "cookie": "c_secure_uid=1; c_secure_pass=c"},
    )
    assert r3.status_code == 200
    site3 = client.get("/api/v1/sites/ttg").json()["data"]
    assert site3["status"] == "failed"
    assert site3["last_error"] and "TimeoutError" in site3["last_error"]

    delete_resp = client.delete("/api/v1/sites/ttg")
    assert delete_resp.status_code == 200
    assert verify_session_calls == 7
