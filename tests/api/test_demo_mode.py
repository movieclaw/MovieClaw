"""公开演示站模式（docs/design/demo-site.md）的行为测试。

演示站把超管与成员的账号密码公布在登录页，守卫是它唯一的安全边界，所以
这里的重点是「默认拒绝」的兜底：以超管身份遍历 OpenAPI 里全部写接口，白名单
之外必须一律 403 DEMO_READ_ONLY——以后新增写接口忘了考虑演示站，这里直接红。

其余覆盖：登录页的演示账号、公开账号不被限速锁死、设备列表与活动页脱敏、
图片代理域名白名单、应用内更新整体失效。
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from movieclaw_api.core.config import get_settings
from movieclaw_api.exceptions import BadRequestException
from movieclaw_api.services import demo as demo_service
from movieclaw_api.services.agent_sessions import reset_agent_session_store
from movieclaw_api.services.auth import reset_auth_state
from movieclaw_api.services.image_proxy import ImageProxy
from movieclaw_api.settings.store import reset_setting_store
from movieclaw_db.crypto import reset_secret_box

_AUTH = "/api/v1/auth"
_ADMIN = {"username": "admin", "password": "movieclaw"}
_MEMBER = {"username": "family", "password": "movieclaw"}


@pytest.fixture
def accounts_file(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text(
        json.dumps(
            {
                "notice": "演示站只读",
                "accounts": [
                    {**_ADMIN, "label": "超级管理员", "description": "全部功能只读"},
                    {**_MEMBER, "label": "家庭成员"},
                ],
                "members": [{"username": "family", "nickname": "家人"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def client(tmp_path, monkeypatch, accounts_file):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / ".secret_key"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("TMDB_API_KEY", "test-key-not-used")
    monkeypatch.setenv("MOVIECLAW_DEMO_ACCOUNTS_FILE", str(accounts_file))
    monkeypatch.setenv("MOVIECLAW_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AGENT_SESSIONS_DIR", str(tmp_path / "agent-sessions"))
    monkeypatch.setenv("AGENT_WORKSPACE_DIR", str(tmp_path / "agent-workspace"))
    monkeypatch.delenv("MOVIECLAW_DEMO_MODE", raising=False)
    monkeypatch.delenv("MOVIECLAW_DEMO_REVIEW_PASSWORD", raising=False)
    get_settings.cache_clear()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    reset_agent_session_store()

    from movieclaw_api.app import create_app

    app = create_app()
    with TestClient(app) as c:
        yield c

    reset_agent_session_store()
    reset_setting_store()
    reset_secret_box()
    reset_auth_state()
    get_settings.cache_clear()


def _enable_demo(monkeypatch) -> None:
    """建站（建号、建成员）走正常模式，之后再切进演示模式——与部署流程一致。"""
    monkeypatch.setenv("MOVIECLAW_DEMO_MODE", "true")
    get_settings.cache_clear()
    demo_service.reset_demo_state()


def _login(client: TestClient, account: dict, **headers: str) -> str:
    client.cookies.clear()
    resp = client.post(
        f"{_AUTH}/login", json={**account, "remember": False}, headers=headers or None
    )
    assert resp.status_code == 200, resp.text
    return client.cookies.get("movieclaw_session")


def _use(client: TestClient, cookie: str) -> None:
    client.cookies.clear()
    client.cookies.set("movieclaw_session", cookie)


def _provision(client: TestClient) -> tuple[str, int]:
    """正常模式下建超管与一个成员，返回 (超管 Cookie, 成员 id)。"""
    assert client.post(f"{_AUTH}/bootstrap", json=_ADMIN).status_code == 200
    admin_cookie = client.cookies.get("movieclaw_session")
    created = client.post("/api/v1/members", json=_MEMBER)
    assert created.status_code == 200, created.text
    return admin_cookie, created.json()["data"]["id"]


def _assert_demo_denied(resp: httpx.Response, *, contains: str | None = None) -> None:
    assert resp.status_code == 403, resp.text
    body = resp.json()
    assert body["code"] == demo_service.DEMO_READ_ONLY_CODE, body
    if contains is not None:
        assert contains in body["message"], body


# ---------------------------------------------------------------------------
# 默认关闭：不开演示模式时产品行为不变
# ---------------------------------------------------------------------------


def test_demo_mode_is_off_by_default(client: TestClient) -> None:
    admin_cookie, member_id = _provision(client)
    _use(client, admin_cookie)
    assert client.get(f"{_AUTH}/bootstrap").json()["data"]["demo"] is None
    assert client.get(f"{_AUTH}/me").json()["data"]["demo"] is False
    # 正常模式下成员管理照常可写
    resp = client.put(f"/api/v1/members/{member_id}", json={"nickname": "家人"})
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# 账号与成员：改密码、改成员、删成员一律拒绝
# ---------------------------------------------------------------------------


def test_demo_blocks_account_and_member_writes(client: TestClient, monkeypatch) -> None:
    admin_cookie, member_id = _provision(client)
    _enable_demo(monkeypatch)
    _use(client, admin_cookie)

    _assert_demo_denied(
        client.put(
            f"{_AUTH}/password",
            json={"old_password": _ADMIN["password"], "new_password": "hijacked-123"},
        ),
        contains="密码",
    )
    _assert_demo_denied(client.put(f"{_AUTH}/profile", json={"nickname": "x"}))
    _assert_demo_denied(
        client.post("/api/v1/members", json={"username": "evil", "password": "evil-pass-1"}),
        contains="成员",
    )
    _assert_demo_denied(client.put(f"/api/v1/members/{member_id}", json={"nickname": "x"}))
    _assert_demo_denied(client.post(f"/api/v1/members/{member_id}/reset-password"))
    _assert_demo_denied(client.put(f"/api/v1/members/{member_id}/status", json={"enabled": False}))
    _assert_demo_denied(client.delete(f"/api/v1/members/{member_id}"))

    # 成员自己也不能改密码
    _login(client, _MEMBER)
    _assert_demo_denied(
        client.put(
            f"{_AUTH}/password",
            json={"old_password": _MEMBER["password"], "new_password": "hijacked-123"},
        )
    )

    # 什么都没变：原密码照常能登录，成员还在
    admin_cookie = _login(client, _ADMIN)
    assert [m["username"] for m in client.get("/api/v1/members").json()["data"]] == ["family"]


def test_demo_allows_browsing_login_and_account_switching(client: TestClient, monkeypatch) -> None:
    admin_cookie, _ = _provision(client)
    _enable_demo(monkeypatch)
    _use(client, admin_cookie)

    me = client.get(f"{_AUTH}/me").json()["data"]
    assert me["demo"] is True and me["role"] == "admin"
    assert client.get("/api/v1/members").status_code == 200
    assert client.get("/api/v1/libraries").status_code == 200

    # 登录（并入账号袋）→ 切换账号 → 退出，都属于访客自己的登录态
    member = client.post(f"{_AUTH}/login", json=_MEMBER)
    assert member.status_code == 200, member.text
    switched = client.post(f"{_AUTH}/accounts/switch", json={"username": "admin"})
    assert switched.status_code == 200, switched.text
    assert client.post(f"{_AUTH}/logout", json={}).status_code == 200


@pytest.mark.parametrize("account", [_ADMIN, _MEMBER])
@pytest.mark.parametrize("client_type", ["tvos", "macos", "androidtv", "windows"])
def test_demo_app_pairing_full_flow(client: TestClient, monkeypatch, account, client_type) -> None:
    """模拟 App 出码、手机批准、App 兑换并访问媒体库，权限跟随批准者。"""
    _provision(client)
    _enable_demo(monkeypatch)
    _login(client, account)
    response = client.post(
        f"{_AUTH}/device/authorize",
        json={"client_type": client_type, "client_name": "演示 App"},
    )
    assert response.status_code == 200, response.text
    grant = response.json()["data"]
    request = client.get(f"{_AUTH}/devices/requests/{grant['user_code']}")
    assert request.status_code == 200, request.text
    assert request.json()["data"]["source_ip"] == ""
    assert client.post(
        f"{_AUTH}/device/token", json={"device_code": grant["device_code"]}
    ).status_code == 202
    approved = client.post(f"{_AUTH}/devices/requests/{grant['user_code']}/approve")
    assert approved.status_code == 200, approved.text
    response = client.post(f"{_AUTH}/device/token", json={"device_code": grant["device_code"]})
    assert response.status_code == 200, response.text
    token = response.json()["data"]["token"]
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get(f"{_AUTH}/me", headers=headers).json()["data"]
    assert (me["username"], me["demo"], me["device"]["kind"]) == (
        account["username"], True, client_type
    )
    assert client.get("/api/v1/libraries", headers=headers).status_code == 200
    _assert_demo_denied(client.post("/api/v1/members", json={}, headers=headers))
    _assert_demo_denied(client.post(
        f"{_AUTH}/devices/cleanup",
        json={"inactive_days": 1, "all": True, "dry_run": False},
        headers=headers,
    ))
    assert client.post(
        f"{_AUTH}/device/token", json={"device_code": grant["device_code"]}
    ).status_code == 400


@pytest.mark.parametrize("client_type", ["cli", "worker"])
def test_demo_rejects_non_app_pairing(client: TestClient, monkeypatch, client_type) -> None:
    _provision(client)
    # 普通模式遗留的配对挑战：切入演示模式后同样不能批准或兑换。
    grant = client.post(
        f"{_AUTH}/device/authorize",
        json={"client_type": client_type, "client_name": "程序设备"},
    ).json()["data"]
    _enable_demo(monkeypatch)
    _assert_demo_denied(client.post(
        f"{_AUTH}/device/authorize",
        json={"client_type": client_type, "client_name": "程序设备"},
    ))
    _assert_demo_denied(client.get(f"{_AUTH}/devices/requests/{grant['user_code']}"))
    _assert_demo_denied(client.post(f"{_AUTH}/devices/requests/{grant['user_code']}/approve"))
    _assert_demo_denied(client.post(
        f"{_AUTH}/device/token", json={"device_code": grant["device_code"]}
    ))


def test_demo_blocks_sensitive_reads(client: TestClient, monkeypatch) -> None:
    admin_cookie, _ = _provision(client)
    _enable_demo(monkeypatch)
    _use(client, admin_cookie)
    _assert_demo_denied(client.get("/api/v1/fs/browse", params={"path": "/"}))
    _assert_demo_denied(client.get("/api/v1/system/logs"))
    _assert_demo_denied(client.get("/api/v1/extension/token"))
    _assert_demo_denied(client.get("/api/v1/sites/catalog"), contains="只读")
    # 完整接口清单：公开账号登录后就能拿，等于绕开了关闭的 /docs
    _assert_demo_denied(client.get("/api/v1/spec"))

    # 发现照常开放、订阅面板能预检，只有确认订阅被拒，并说明演示站不会真的下载
    for method, operation in [
        ("GET", "ui.discovery.get"),
        ("GET", "discover.filter-titles"),
        ("POST", "search.titles"),
        ("POST", "ui.subscriptions.preview-title"),
    ]:
        assert demo_service.rejection_for(method, operation) is None, operation
    _assert_demo_denied(
        client.post("/api/v1/subscriptions", json={"title_ref": "tmdb:movie:1"}),
        contains="不能真的订阅",
    )


# ---------------------------------------------------------------------------
# 守护测试：白名单之外的写接口一律拒绝
# ---------------------------------------------------------------------------


def test_every_unlisted_write_is_rejected_in_demo_mode(client: TestClient, monkeypatch) -> None:
    """行为级默认拒绝：以超管身份请求 OpenAPI 里每一条写接口，白名单之外必须
    403 DEMO_READ_ONLY（守卫先于参数校验与业务逻辑执行，哑参数足够）。"""
    from api.test_auth import fill_path_params

    admin_cookie, _ = _provision(client)
    # 生产环境刻意关闭 HTTP 接口清单；守护测试直接枚举应用，仍覆盖全部业务路由。
    openapi = client.app.openapi()
    _enable_demo(monkeypatch)
    _use(client, admin_cookie)

    checked = 0
    for path, methods in openapi["paths"].items():
        url = fill_path_params(path)
        for method, operation in methods.items():
            if method.upper() in {"GET", "HEAD", "OPTIONS"}:
                continue
            if operation["operationId"] in demo_service.ALLOWED_WRITE_OPERATIONS:
                continue
            resp = client.request(method.upper(), url, json={})
            assert resp.status_code == 403 and resp.json()["code"] == "DEMO_READ_ONLY", (
                f"演示站守卫漏挡写接口：{method.upper()} {path}（{operation['operationId']}）"
                f" → {resp.status_code} {resp.text[:200]}"
            )
            checked += 1
            # 被拒的请求可能换掉了当前会话以外的任何东西——保险起见每次复位 Cookie
            _use(client, admin_cookie)

    assert checked > 100, f"守护测试只扫到 {checked} 条写接口，枚举逻辑可能失效"


def test_demo_tables_reference_real_operations(client: TestClient) -> None:
    """白名单 / 黑名单里的 operation_id 都必须真实存在：接口改名后这里提醒同步。"""
    openapi = client.app.openapi()
    operations = {
        op["operationId"] for methods in openapi["paths"].values() for op in methods.values()
    }
    missing_writes = demo_service.ALLOWED_WRITE_OPERATIONS - operations
    missing_reads = set(demo_service.BLOCKED_READ_OPERATIONS) - operations
    missing_review = set(demo_service.REVIEW_BLOCKED_OPERATIONS) - operations
    assert not missing_writes, f"演示站写白名单里有不存在的接口：{sorted(missing_writes)}"
    assert not missing_reads, f"演示站读黑名单里有不存在的接口：{sorted(missing_reads)}"
    assert not missing_review, f"审核账号黑名单里有不存在的接口：{sorted(missing_review)}"


@pytest.mark.parametrize("account", [_ADMIN, _MEMBER])
def test_demo_allows_reel_browsing_and_events(client: TestClient, monkeypatch, account) -> None:
    """主干新增刷片：公开账号仍能浏览、上报曝光；媒体管理写操作继续默认拒绝。"""
    _provision(client)
    _enable_demo(monkeypatch)
    _login(client, account)
    assert client.get("/api/v1/reels").status_code == 200
    assert client.get("/api/v1/reels/facets").status_code == 200
    resp = client.post(
        "/api/v1/reels/events", json={"events": [{"reel_id": "demo-reel", "kind": "impression"}]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["accepted"] == 1


def test_demo_accepts_qoe_reports_but_blocks_diagnostic_reads(
    client: TestClient, monkeypatch
) -> None:
    """新播放记录允许收尾上报，但不能经编号明细或小样本统计看到其他访客的日志与文字。"""
    _provision(client)
    _enable_demo(monkeypatch)
    resp = client.post(
        "/api/v1/playback/metrics",
        json={
            "attempt_id": "demo-qoe",
            "tier": 0,
            "engine": "native",
            "client": "web",
            "outcome": "failed",
            "log_tail": "访客的诊断日志",
        },
    )
    assert resp.status_code == 200, resp.text
    _assert_demo_denied(client.get("/api/v1/playback/attempts/demo-qoe"))
    _assert_demo_denied(client.get("/api/v1/playback/stats/qoe"))
    # 活动页现用的不含日志的档位汇总仍可读。
    assert client.get("/api/v1/playback/stats").status_code == 200


# ---------------------------------------------------------------------------
# 登录页账号提示与限速
# ---------------------------------------------------------------------------


def test_demo_bootstrap_lists_public_accounts(client: TestClient, monkeypatch) -> None:
    _provision(client)
    _enable_demo(monkeypatch)
    client.cookies.clear()
    demo = client.get(f"{_AUTH}/bootstrap").json()["data"]["demo"]
    assert demo["notice"] == "演示站只读"
    assert [(a["username"], a["password"], a["label"]) for a in demo["accounts"]] == [
        ("admin", "movieclaw", "超级管理员"),
        ("family", "movieclaw", "家庭成员"),
    ]


def test_demo_public_accounts_cannot_be_locked_out(client: TestClient, monkeypatch) -> None:
    """故意输错公开账号的密码不会把别的访客锁在门外；非公开用户名照常限速。"""
    _provision(client)
    _enable_demo(monkeypatch)
    client.cookies.clear()
    for _ in range(8):
        wrong = client.post(f"{_AUTH}/login", json={"username": "admin", "password": "wrong"})
        assert wrong.status_code == 401
    assert client.post(f"{_AUTH}/login", json=_ADMIN).status_code == 200

    statuses = [
        client.post(f"{_AUTH}/login", json={"username": "nobody", "password": "wrong"}).status_code
        for _ in range(6)
    ]
    assert statuses[-1] == 429


# ---------------------------------------------------------------------------
# 访客隐私
# ---------------------------------------------------------------------------


def test_demo_hides_other_visitors_devices(client: TestClient, monkeypatch) -> None:
    _provision(client)
    _enable_demo(monkeypatch)
    # 两位访客先后用同一个公开账号登录（设备名来自各自的 User-Agent）
    _login(client, _ADMIN, **{"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Firefox/130.0"})
    mine = _login(
        client, _ADMIN, **{"User-Agent": "Mozilla/5.0 (Macintosh; Mac OS X 10_15_7) Safari/605.1"}
    )
    _use(client, mine)
    devices = client.get(f"{_AUTH}/devices").json()["data"]
    others = [d for d in devices if not d["current"]]
    assert others, devices
    for device in others:
        assert device["name"].startswith("其他访客的")
        assert device["last_seen_ip"] is None
        assert device["platform"] is None


def test_anonymous_playback_client_keeps_only_server_derived_names() -> None:
    assert demo_service.anonymous_playback_client("MovieClaw iOS", "iPhone · iOS 26.0") == (
        "MovieClaw iOS",
        "iPhone · iOS 26.0",
    )
    # Jellyfin 协议的客户端名与设备名是访客自报的任意文字
    assert demo_service.anonymous_playback_client("任意文字", "任意设备名") == (
        "第三方播放器",
        "访客设备",
    )


# ---------------------------------------------------------------------------
# 图片代理与应用内更新
# ---------------------------------------------------------------------------


async def _fake_resolver(host: str) -> list[str]:
    return ["93.184.216.34"]


async def test_demo_image_proxy_only_serves_allowed_hosts(monkeypatch) -> None:
    from movieclaw_api.services.image_proxy import _demo_allowed_hosts

    _enable_demo(monkeypatch)
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "image/jpeg"}, content=b"jpeg")

    proxy = ImageProxy(
        transport=httpx.MockTransport(handler),
        resolver=_fake_resolver,
        allowed_host_suffixes=_demo_allowed_hosts(),
    )
    content, _ = await proxy.fetch("https://image.tmdb.org/t/p/w500/a.jpg")
    assert content == b"jpeg"
    content, _ = await proxy.fetch("https://assets.fanart.tv/fanart/a.jpg")
    assert content == b"jpeg"
    with pytest.raises(BadRequestException):
        await proxy.fetch("https://img.example-host.com/a.png")
    # 后缀匹配按域名边界，不能被 eviltmdb.org 这类名字骗过
    with pytest.raises(BadRequestException):
        await proxy.fetch("https://eviltmdb.org/a.png")
    await proxy.aclose()
    get_settings.cache_clear()


def test_demo_disables_in_app_update(monkeypatch) -> None:
    from movieclaw_api.services import app_update

    monkeypatch.setenv("MOVIECLAW_RUNTIME_VERSION", "17")
    monkeypatch.delenv("MOVIECLAW_DEMO_MODE", raising=False)
    get_settings.cache_clear()
    try:
        assert app_update._runtime_version() == 17
        monkeypatch.setenv("MOVIECLAW_DEMO_MODE", "true")
        get_settings.cache_clear()
        assert app_update._runtime_version() is None
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 上线安全：空库不能被抢注、登录与冒用演示设备
# ---------------------------------------------------------------------------


def test_demo_mode_rejects_bootstrap_on_empty_data(client: TestClient, monkeypatch) -> None:
    """data/ 被清空后以演示模式启动：首次引导必须被拒，陌生人不能抢注超管。"""
    _enable_demo(monkeypatch)
    _assert_demo_denied(client.post(f"{_AUTH}/bootstrap", json=_ADMIN))


def test_demo_closes_api_docs_regardless_of_app_env(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    _enable_demo(monkeypatch)
    from movieclaw_api.app import create_app

    app = create_app()
    assert app.docs_url is None and app.openapi_url is None and app.redoc_url is None


def test_demo_limits_login_rate_per_address(client: TestClient, monkeypatch) -> None:
    """公开账号不按用户名锁定，但按来源地址限频：脚本刷登录拖不垮服务。"""
    _provision(client)
    _enable_demo(monkeypatch)
    monkeypatch.setattr(demo_service, "LOGIN_LIMIT_UNKNOWN_ADDRESS", 3)
    monkeypatch.setattr(demo_service, "LOGIN_LIMIT_PER_ADDRESS", 3)
    client.cookies.clear()
    statuses = [client.post(f"{_AUTH}/login", json=_ADMIN).status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]
    body = client.post(f"{_AUTH}/login", json=_MEMBER).json()
    assert body["code"] == "TOO_MANY_ATTEMPTS" and "登录过于频繁" in body["message"]


def test_demo_login_rate_limit_is_off_outside_demo_mode(monkeypatch) -> None:
    monkeypatch.delenv("MOVIECLAW_DEMO_MODE", raising=False)
    get_settings.cache_clear()
    monkeypatch.setattr(demo_service, "LOGIN_LIMIT_PER_ADDRESS", 0)
    demo_service.ensure_login_allowed("203.0.113.9")  # 不抛


def test_spoofed_seeded_device_only_shows_preset_text() -> None:
    """访客走 Jellyfin 登录时自报设备标识，冒用演示设备也只能显示预设文案。"""
    from movieclaw_api.services import demo_activity

    assert demo_activity.display_client("demo-family-atv", "不当文字", "不当文字") == (
        "Infuse",
        "客厅 Apple TV",
    )
    # 只是前缀相同不算演示设备，按访客脱敏
    assert not demo_activity.is_seeded_device("demo-anything")
    assert demo_activity.display_client("demo-anything", "不当文字", "不当文字") == (
        "第三方播放器",
        "访客设备",
    )


# ---------------------------------------------------------------------------
# App Store 审核账号（demo-site.md §9）：私密账号不受只读限制，公开账号照旧
# ---------------------------------------------------------------------------

_REVIEW = {"username": "appreview", "password": "review-secret-2026"}


def _enable_review(monkeypatch) -> None:
    monkeypatch.setenv("MOVIECLAW_DEMO_REVIEW_PASSWORD", _REVIEW["password"])
    _enable_demo(monkeypatch)


def _app_login(client: TestClient, account: dict) -> httpx.Response:
    client.cookies.clear()
    return client.post(
        f"{_AUTH}/device/login",
        json={
            **account,
            "client": {"kind": "ios", "installation_id": "review-phone", "name": "iPhone"},
        },
    )


def test_review_account_uses_admin_writes_while_public_stays_read_only(
    client: TestClient, monkeypatch
) -> None:
    admin_cookie, member_id = _provision(client)
    _enable_review(monkeypatch)

    resp = _app_login(client, _REVIEW)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["session"]["role"] == "admin"
    # 审核账号按普通服务器呈现：网页据 demo 标记藏资源搜索、挂只读横幅
    assert data["session"]["demo"] is False
    bearer = {"Authorization": f"Bearer {data['token']}"}
    assert client.get(f"{_AUTH}/me", headers=bearer).json()["data"]["demo"] is False

    # 公开账号挡住的写操作与敏感读，审核账号都能用
    created = client.post(
        "/api/v1/members",
        json={"username": "reviewer-made", "password": "member-pass-1"},
        headers=bearer,
    )
    assert created.status_code == 200, created.text
    renamed = client.put(f"/api/v1/members/{member_id}", json={"nickname": "家人"}, headers=bearer)
    assert renamed.status_code == 200, renamed.text
    assert client.get("/api/v1/system/logs", headers=bearer).status_code == 200
    assert client.get("/api/v1/sites/catalog", headers=bearer).status_code == 200

    # 安全底线：预先接好的资源链路与部署的版本，审核账号也动不了
    for path, wording in [
        ("/api/v1/downloaders", "预先配置"),
        ("/api/v1/sites", "预先配置"),
        ("/api/v1/app/update/apply", "版本"),
    ]:
        _assert_demo_denied(client.post(path, json={}, headers=bearer), contains=wording)

    # 网页登录同样认得
    client.cookies.clear()
    web = client.post(f"{_AUTH}/login", json={**_REVIEW, "remember": False})
    assert web.status_code == 200 and web.json()["data"]["demo"] is False
    assert client.put(f"{_AUTH}/profile", json={"nickname": "审核"}).status_code == 200

    # 公开的超管照旧只读，看不到日志
    _use(client, admin_cookie)
    assert client.get(f"{_AUTH}/me").json()["data"]["demo"] is True
    _assert_demo_denied(
        client.post("/api/v1/members", json={"username": "evil", "password": "evil-pass-1"}),
        contains="成员",
    )
    _assert_demo_denied(client.get("/api/v1/system/logs"))


def test_review_account_survives_restart_and_rejects_wrong_password(
    client: TestClient, monkeypatch
) -> None:
    _provision(client)
    _enable_review(monkeypatch)

    assert _app_login(client, {**_REVIEW, "password": "wrong-password"}).status_code == 401
    token = _app_login(client, _REVIEW).json()["data"]["token"]

    # 名单落盘：进程重启（缓存清空）后同一枚凭证仍被认出
    demo_service.reset_demo_state()
    resp = client.post(
        "/api/v1/members",
        json={"username": "after-restart", "password": "member-pass-1"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text


def test_review_account_is_off_without_a_password(client: TestClient, monkeypatch) -> None:
    _provision(client)
    _enable_demo(monkeypatch)
    # 没配审核密码：审核用户名就是个不存在的账号，任何密码都登不上
    assert _app_login(client, {**_REVIEW, "password": "anything-1"}).status_code == 401
    assert demo_service.is_review_token("mclaw_anything") is False


def test_review_account_gets_the_real_ai_model_and_its_own_sessions(
    client: TestClient, monkeypatch
) -> None:
    """公开访客用预设回复的演示模型；审核账号用部署者配好的真实模型，会话只对它可见。"""
    from movieclaw_api.api.routes import agent as agent_routes
    from movieclaw_api.services import agent_toolkit, demo_agent

    admin_cookie, _ = _provision(client)
    _enable_review(monkeypatch)
    bearer = {"Authorization": f"Bearer {_app_login(client, _REVIEW).json()['data']['token']}"}

    _use(client, admin_cookie)
    public_models = client.get("/api/v1/llm/models").json()["data"]
    assert [m["ref"] for m in public_models] == [demo_agent.DEMO_MODEL]
    _assert_demo_denied(client.post("/api/v1/llm/providers", json={}))

    # 审核账号看到的是真实配置：还没接模型时为空，发消息提示去接入，而不是演示站拒绝
    client.cookies.clear()
    assert client.get("/api/v1/llm/models", headers=bearer).json()["data"] == []
    assert client.get("/api/v1/llm/providers", headers=bearer).json()["data"] == []
    resp = client.post("/api/v1/sessions", json={"content": "你好"}, headers=bearer)
    assert resp.status_code == 404 and "模型接入" in resp.json()["message"], resp.text

    # 接好模型后（这里用演示路由器顶替真实供应商）：走真实工具，令牌也算审核凭证
    issued: list[str] = []
    real_issue = agent_toolkit.auth_service.issue_agent_token

    async def _issue(session_id: str) -> str:
        issued.append(await real_issue(session_id))
        return issued[-1]

    async def _router(_session):
        return demo_agent.router()

    monkeypatch.setattr(agent_routes, "acquire_llm_router", _router)
    monkeypatch.setattr(agent_toolkit.auth_service, "issue_agent_token", _issue)
    started = client.post("/api/v1/sessions", json={"content": "你好"}, headers=bearer)
    assert started.status_code == 202, started.text
    session_id = started.json()["data"]["session_id"]
    assert issued and demo_service.is_review_token(issued[0])

    def _listed(**kwargs) -> list[str]:
        return [s["id"] for s in client.get("/api/v1/sessions", **kwargs).json()["data"]]

    # 审核账号不拿预置对话，只看见自己开的会话；重启后仍在
    assert _listed(headers=bearer) == [session_id]
    demo_service.reset_demo_state()
    assert _listed(headers=bearer) == [session_id]
    assert client.get(f"/api/v1/sessions/{session_id}", headers=bearer).status_code == 200

    # 公开访客看不见审核账号的会话
    _use(client, admin_cookie)
    assert session_id not in _listed()
    assert client.get(f"/api/v1/sessions/{session_id}").status_code == 404


def test_review_agent_tokens_expire(monkeypatch) -> None:
    _enable_review(monkeypatch)
    demo_service.remember_review_agent_token("expired-token", ttl_seconds=-1)
    demo_service.remember_review_agent_token("live-token", ttl_seconds=60)
    assert demo_service.is_review_token("expired-token") is False
    assert demo_service.is_review_token("live-token") is True
    demo_service.reset_demo_state()


def test_demo_guard_covers_dynamic_plugin_routes(client: TestClient, monkeypatch) -> None:
    """主干把插件路由移到顶层后，也必须保留演示站的默认只读保护。"""
    from fastapi import APIRouter

    from movieclaw_api.plugins.keys import PLUGIN_ROUTES
    from movieclaw_kernel import Entry, plugin

    calls = []

    @plugin("demo-sync-write", title="演示只读验证", inject=(PLUGIN_ROUTES,))
    async def apply(ctx):
        router = APIRouter()

        @router.post("/write", operation_id="plugins.demo-sync-write.write")
        async def write():
            calls.append(True)
            return {"saved": True}

        ctx.use(PLUGIN_ROUTES).mount(ctx, router, zone="admin")

    admin_cookie, _ = _provision(client)
    client.portal.call(client.app.state.kernel.mount, Entry("demo-sync-write", apply))
    _enable_review(monkeypatch)
    _use(client, admin_cookie)
    _assert_demo_denied(client.post("/api/v1/plugins/demo-sync-write/write"))
    assert calls == []
    _login(client, _REVIEW)
    assert client.post("/api/v1/plugins/demo-sync-write/write").status_code == 200
    assert calls == [True]


# ---------------------------------------------------------------------------
# 访客各看各的：公开超管账号的个人观看状态按登录设备分开
# ---------------------------------------------------------------------------


async def _add_films(tmp_path) -> list[int]:
    from movieclaw_db.engine import get_database
    from movieclaw_db.models import FileSource, FileState, LibraryFile, MediaItem
    from movieclaw_db.repositories.library_repo import LibraryRepository

    async with get_database().session() as session:
        library = await LibraryRepository(session).create(
            name="动画短片", kind="movie", root_paths=[str(tmp_path)]
        )
        films = [
            MediaItem(kind="movie", tmdb_id=900 + i, title=f"短片 {i}", original_title=f"Short {i}")
            for i in range(6)
        ]
        session.add_all(films)
        await session.flush()
        for film in films:
            path = tmp_path / f"{film.id}.mp4"
            path.write_bytes(b"x")
            session.add(
                LibraryFile(
                    library_id=library.id,
                    media_item_id=film.id,
                    file_path=str(path),
                    size_bytes=1,
                    source=FileSource.SCANNED,
                    duration_seconds=600,
                    state=FileState.IN_PLACE,
                )
            )
        await session.commit()
        return [film.id for film in films]


def _visitor(client: TestClient, installation: str, account: dict = _ADMIN) -> dict[str, str]:
    """一位用 App 进来的访客，返回他的请求头。"""
    client.cookies.clear()
    resp = client.post(
        f"{_AUTH}/device/login",
        json={
            **account,
            "client": {
                "kind": "ios",
                "installation_id": f"visitor-{installation}",
                "name": "iPhone",
            },
        },
    )
    assert resp.status_code == 200, resp.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def _continue_watching(client: TestClient, headers: dict) -> dict[int, int]:
    rows = client.get("/api/v1/playback/up-next", headers=headers).json()["data"]["items"]
    return {row["media_item_id"]: row["position_ms"] for row in rows}


def _favorites(client: TestClient, headers: dict) -> set[int]:
    rows = client.get("/api/v1/playback/favorites", headers=headers).json()["data"]["items"]
    return {row["media_item_id"] for row in rows}


def test_visitors_watch_state_is_separate_per_device(
    client: TestClient, monkeypatch, tmp_path
) -> None:
    """两位访客同用公开超管：开局都有演示的续播与收藏，之后互不影响。"""
    from movieclaw_api.services.demo_activity import seed_demo_data

    _provision(client)
    films = client.portal.call(_add_films, tmp_path)
    client.portal.call(seed_demo_data)
    _enable_demo(monkeypatch)
    alice, bob = _visitor(client, "phone-a"), _visitor(client, "phone-b")

    opening = _continue_watching(client, alice)
    assert opening and opening == _continue_watching(client, bob)
    assert all(position <= 420_000 for position in opening.values()), "续播点不落在片尾"
    favorites = _favorites(client, alice)
    assert favorites and favorites == _favorites(client, bob)

    # Alice 把一部看到九分钟、收藏一部、取消一部
    film = next(iter(opening))
    fresh = next(i for i in films if i not in favorites)
    dropped = next(iter(favorites))
    for event, position in (("start", None), ("progress", 300_000), ("stop", 500_000)):
        resp = client.post(
            "/api/v1/playback/progress",
            json={
                "media_item_id": film,
                "event": event,
                "position_ms": position,
                "device_id": "player-a",
            },
            headers=alice,
        )
        assert resp.status_code == 200, resp.text
    for item, favorite in ((fresh, True), (dropped, False)):
        resp = client.post(
            "/api/v1/playback/marks",
            json={"media_item_id": item, "favorite": favorite},
            headers=alice,
        )
        assert resp.status_code == 200, resp.text

    assert _continue_watching(client, alice)[film] == 500_000
    assert _favorites(client, alice) == favorites - {dropped} | {fresh}
    # Bob 与之后才来的 Carol 看到的仍是开局的样子；服务重启后 Alice 的还在
    assert _continue_watching(client, bob) == opening
    assert _favorites(client, bob) == favorites
    carol = _visitor(client, "phone-c")
    assert _continue_watching(client, carol) == opening
    demo_service.reset_demo_state()
    assert _continue_watching(client, alice)[film] == 500_000

    # 播放记录仍记在超管名下：活动页不会多出一个陌生成员
    history = client.get("/api/v1/playback/history?limit=50", headers=bob).json()["data"]["entries"]
    assert {e["member_name"] for e in history} <= {"admin", "family"}
    assert any(e["watched_ms"] and e["client"] for e in history)
    stats = client.get("/api/v1/playback/stats/watch", headers=bob).json()["data"]
    assert {m["member_id"] for m in stats["by_member"]} <= {0, 1}


def test_visitor_can_report_offline_viewings(client: TestClient, monkeypatch, tmp_path) -> None:
    """App 播放下载好的影片后补传观看记录：重发不翻倍，也只影响自己。"""
    _provision(client)
    films = client.portal.call(_add_films, tmp_path)
    _enable_demo(monkeypatch)
    alice, bob = _visitor(client, "phone-a"), _visitor(client, "phone-b")
    record = {
        "viewing_id": "a-viewing-0001",
        "media_item_id": films[0],
        "started_at": "2026-01-01T10:00:00Z",
        "updated_at": "2026-01-01T10:05:00Z",
        "position_ms": 300_000,
        "watched_ms": 300_000,
        "duration_ms": 600_000,
        "ended": True,
    }
    body = {"sent_at": "2026-01-01T10:06:00Z", "records": [record]}
    for _ in range(2):
        resp = client.post("/api/v1/playback/viewings", json=body, headers=alice)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["results"][0]["status"] == "applied"
    assert _continue_watching(client, alice) == {films[0]: 300_000}
    assert _continue_watching(client, bob) == {}
    history = client.get("/api/v1/playback/history", headers=bob).json()["data"]["entries"]
    assert [e["member_name"] for e in history] == ["admin"]


def test_member_and_normal_mode_keep_account_state(
    client: TestClient, monkeypatch, tmp_path
) -> None:
    """只有公开超管按设备分开：成员账号照旧按人；不开演示模式时超管各设备同步。"""
    _provision(client)
    films = client.portal.call(_add_films, tmp_path)

    def _shared(first: dict, second: dict, item: int) -> bool:
        body = {"media_item_id": item, "favorite": True}
        assert client.post("/api/v1/playback/marks", json=body, headers=first).status_code == 200
        return item in _favorites(client, second)

    assert _shared(_visitor(client, "pad-a"), _visitor(client, "pad-b"), films[0])
    _enable_demo(monkeypatch)
    member = [_visitor(client, f"m-{i}", _MEMBER) for i in range(2)]
    assert _shared(*member, films[1])
    assert not _shared(_visitor(client, "pad-c"), _visitor(client, "pad-d"), films[2])


# ---------------------------------------------------------------------------
# App 里的媒体库助手
# ---------------------------------------------------------------------------


def test_library_assistant_in_demo_mode(client: TestClient, monkeypatch, tmp_path) -> None:
    """App 的助手：预置对话与回复只讲媒体库；网页的助手仍是原来那一套。"""
    import time

    from movieclaw_api.services import demo_agent
    from movieclaw_api.services.demo_activity import seed_demo_data

    _provision(client)
    client.portal.call(_add_films, tmp_path)
    client.portal.call(seed_demo_data)
    _enable_demo(monkeypatch)
    app, web = _visitor(client, "phone-a"), _visitor(client, "phone-b")
    me = client.get(f"{_AUTH}/me", headers=app).json()["data"]
    assert me["demo"] and me["capabilities"]["library_assistant"]

    def _list(headers: dict, scope: str) -> list[dict]:
        resp = client.get("/api/v1/sessions", params={"scope": scope}, headers=headers)
        return resp.json()["data"]

    def _transcript(session_id: str, headers: dict) -> str:
        resp = client.get(f"/api/v1/sessions/{session_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        return json.dumps(resp.json()["data"], ensure_ascii=False)

    def _wait(session_id: str, headers: dict) -> str:
        for _ in range(200):
            row = next(s for s in _list(headers, "library") if s["id"] == session_id)
            if not row["running"]:
                return _transcript(session_id, headers)
            time.sleep(0.1)
        raise AssertionError("回复没有结束")

    banned = ("订阅", "下载", "资源", "subscription", "服务器")
    presets = _list(app, "library")
    assert len(presets) == len(demo_agent._LIBRARY_CASES)
    for row in presets:
        text = _transcript(row["id"], app)
        assert not [w for w in banned if w in text], text
    assert len(_list(web, "full")) == len(demo_agent._CASES)
    assert any("订阅" in _transcript(s["id"], web) for s in _list(web, "full"))
    assert client.get(f"/api/v1/sessions/{presets[0]['id']}", headers=web).status_code == 404

    # 在预置对话里接着聊、重试，再新开一个问订阅：都只讲媒体库
    ask = {"session_id": presets[0]["id"], "content": "你好，你能做什么？"}
    assert client.post("/api/v1/sessions", json=ask, headers=app).status_code == 202
    text = _wait(presets[0]["id"], app)
    assert "媒体库助手" in text and not [w for w in banned if w in text], text
    created = client.post(
        "/api/v1/sessions", json={"content": "帮我追剧", "scope": "library"}, headers=app
    )
    assert created.status_code == 202, created.text
    session_id = created.json()["data"]["session_id"]
    text = _wait(session_id, app)
    assert "预先准备好" in text and not [w for w in banned if w in text], text
    retried = client.post(
        f"/api/v1/sessions/{session_id}/retry",
        json={"message_id": created.json()["data"]["message_id"], "content": "你好"},
        headers=app,
    )
    assert retried.status_code == 202, retried.text
    assert "媒体库助手" in _wait(session_id, app)
    assert session_id in {s["id"] for s in _list(app, "library")}
    assert session_id not in {s["id"] for s in _list(web, "library")}
