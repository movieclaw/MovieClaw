"""网页请求预算：生产构建 + 真后端 + 真浏览器（docs/design/performance.md §3.4）。

开发模式下 React 会把每个 effect 跑两遍，请求数看不准，所以现场做一次生产构建（约一分钟）。
守五件事：

1. 打开主要页面时，同一个接口不重复请求，也不预取海报背后的详情页；
2. 互不依赖的请求不排队等彼此：登录着就只问一次登录状态，首页各行各取各的；
3. 只下载正在用的那种语言；换语言不刷新页面，只补下载新的一种；下载不到就隔一会儿再试；
4. 看不见的页面不占连接：浏览器对同一地址最多开六条，标签页一多就会互相堵死；
5. 任务列表靠事件流更新，流不通才频繁轮询。

标 integration：要 pnpm（apps/web 已 install）与 Playwright Chromium，CI 不跑。本地：
``pytest -m integration tests/e2e/test_web_request_budget_browser.py``。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pytest

from . import test_theme_device_class_browser as theme
from .test_i18n_kind_wall_browser import _seed
from .test_i18n_subscription_cancel_browser import _run

pytestmark = theme.pytestmark
DIST_DIR = ".next-e2e-prod"


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    root = tmp_path_factory.mktemp("web-request-budget")
    data = root / "data"
    data.mkdir()
    (root / "tmdb.log").touch()
    api_port, web_port = theme._free_port(), theme._free_port()
    database_url = f"sqlite+aiosqlite:///{(data / 'app.db').as_posix()}"
    api_env = {
        **os.environ,
        "APP_ENV": "local",
        "APP_RELOAD": "false",
        "APP_PORT": str(api_port),
        "DATABASE_URL": database_url,
        "METADATA_DIR": str(data / "metadata"),
        "LOG_DIR": str(data / "logs"),
        "SECRET_KEY_FILE": str(data / ".secret_key"),
        "E2E_TMDB_LOG": str(root / "tmdb.log"),
        # 定时任务会让任务列表自己刷新，数请求时不能有它们
        "SCHEDULER_ENABLED": "false",
    }
    web_env = {
        **os.environ,
        "NEXT_DIST_DIR": DIST_DIR,
        "NEXT_TELEMETRY_DISABLED": "1",
        "MOVIECLAW_API_PROXY_TARGET": f"http://127.0.0.1:{api_port}",
    }
    # next build 会把构建目录写进这两个文件，用完还原
    rewritten = {
        path: path.read_bytes()
        for path in (theme.WEB / "tsconfig.json", theme.WEB / "next-env.d.ts")
    }
    processes = []
    with (root / "api.log").open("w") as api_log, (root / "web.log").open("w") as web_log:
        try:
            launcher = str(Path(__file__).with_name("_api_launcher.py"))
            processes.append(
                subprocess.Popen(
                    [sys.executable, launcher],
                    env=api_env,
                    cwd=root,
                    stdout=api_log,
                    stderr=subprocess.STDOUT,
                )
            )
            web = {
                "env": web_env,
                "cwd": theme.WEB,
                "stdout": web_log,
                "stderr": subprocess.STDOUT,
            }
            subprocess.run([theme.PNPM, "build"], check=True, **web)
            processes.append(subprocess.Popen([theme.PNPM, "start", "-p", str(web_port)], **web))
            base = f"http://127.0.0.1:{web_port}"
            theme._wait_http(f"http://127.0.0.1:{api_port}/api/v1/auth/bootstrap", 300)
            theme._wait_http(f"{base}/login", 60)
            yield {"base": base, "database_url": database_url, "data": data}
        finally:
            for process in processes:
                theme._stop(process)
            for process in processes:
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
            for path, content in rewritten.items():
                path.write_bytes(content)
            shutil.rmtree(theme.WEB / DIST_DIR, ignore_errors=True)


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        # Playwright 默认关掉往返缓存，这里要和真实浏览器一样
        chromium = p.chromium.launch(
            ignore_default_args=["--disable-back-forward-cache"], **theme._chromium_kwargs()
        )
        yield chromium
        chromium.close()


@pytest.fixture(scope="module")
def admin(stack, browser):
    account = theme._Account(browser, stack["base"])
    yield account
    account.close()


@pytest.fixture(scope="module")
def library(stack, admin):
    """一个 62 部电影的库（另有剧集库），返回它的编号。"""
    return _run(_seed(stack))["libraries"][0]


class _Traffic:
    """一个页面发过的接口请求，以及其中还没等到回应的（任务事件流一直连着，不算）。"""

    def __init__(self, page) -> None:
        self.page = page
        self.sent: list[str] = []
        self.waiting: set = set()
        page.on("request", self._started)
        page.on("requestfinished", self.waiting.discard)
        page.on("requestfailed", self.waiting.discard)

    def _started(self, request) -> None:
        if request.resource_type == "fetch":
            self.sent.append(request.url)
            self.waiting.add(request)

    def open(self, url: str) -> None:
        """打开一页，等到发出的请求都有回应、一秒半内没有新的。"""
        self.sent.clear()
        self.waiting.clear()
        self.page.goto(url, wait_until="domcontentloaded")
        deadline, quiet, seen = time.monotonic() + 15, 0, 0
        while quiet < 3:
            stuck = [request.url for request in self.waiting]
            assert time.monotonic() < deadline, f"{url} 一直打不开，在等：{stuck}"
            self.page.wait_for_timeout(500)
            quiet = quiet + 1 if self.sent and len(self.sent) == seen and not self.waiting else 0
            seen = len(self.sent)


@pytest.mark.parametrize(
    "path",
    ["/", "/library", "/library/{}", "/library/kind/movie", "/activity", "/subscriptions"],
)
def test_opening_a_page_requests_nothing_twice(stack, browser, admin, library, path):
    context = browser.new_context(
        storage_state=admin.state, viewport={"width": 1440, "height": 900}
    )
    traffic = _Traffic(context.new_page())
    # 第一次打开要记下语言、界面偏好，从第二次开始数
    for _ in range(2):
        traffic.open(stack["base"] + path.format(library))
    assert {url: times for url, times in Counter(traffic.sent).items() if times > 1} == {}
    assert [url for url in traffic.sent if "/item/" in url and "_rsc=" in url] == []
    context.close()


def test_home_rows_do_not_wait_for_each_other(stack, browser, admin, library):
    from playwright.sync_api import expect

    page = browser.new_page(storage_state=admin.state)
    held = []
    page.route("**/api/v1/playback/up-next?*", held.append)
    page.goto(f"{stack['base']}/library", wait_until="domcontentloaded")
    # 「接下来继续」一直没回来，库里的海报照常出现
    expect(page.get_by_test_id(f"home-row-lib:{library}").get_by_role("link").first).to_be_visible()
    assert len(held) == 1
    page.close()


def test_customized_home_is_loaded_once_in_a_new_browser(stack, browser, admin, library):
    """新浏览器还不知道用户排过首页：不能先按默认布局把各行取一遍，偏好到了又整页重取。"""
    context = browser.new_context(storage_state=admin.state)
    url = f"{stack['base']}/api/v1/ui/preferences"
    preferences = context.request.get(url).json()["data"]
    rows = [{"id": "up-next", "hidden": True}, {"id": f"lib:{library}", "sort": "rating"}]
    assert context.request.put(url, data={**preferences, "home": {"rows": rows}}).ok
    try:
        traffic = _Traffic(context.new_page())
        traffic.open(f"{stack['base']}/library")
        assert {url: times for url, times in Counter(traffic.sent).items() if times > 1} == {}
        assert any(f"/libraries/{library}/items?sort=rating" in url for url in traffic.sent)
        assert not any("/playback/up-next" in url for url in traffic.sent)
    finally:
        assert context.request.put(url, data=preferences).ok
    context.close()


def test_signed_in_visit_asks_for_the_session_once(stack, browser, admin):
    """登录着就说明系统早已初始化，不必先问一句「初始化没有」；没登录时才按它决定去哪。"""
    context = browser.new_context(storage_state=admin.state)
    traffic = _Traffic(context.new_page())
    traffic.open(f"{stack['base']}/library/favorites")
    asked = [url.rpartition("/auth/")[2] for url in traffic.sent if "/auth/" in url]
    assert asked == ["me"]
    context.close()

    context = browser.new_context()
    page = context.new_page()
    page.goto(f"{stack['base']}/library/manage?tab=shares")
    page.wait_for_url("**/login?next=%2Flibrary%2Fmanage%3Ftab%3Dshares")

    # 新装机还没有管理员：直接到引导页，不经登录页
    page = context.new_page()
    visited: list[str] = []
    page.on("framenavigated", lambda frame: visited.append(frame.url))
    page.route(
        "**/api/v1/auth/bootstrap",
        lambda route: route.fulfill(json={"success": True, "data": {"initialized": False}}),
    )
    page.goto(f"{stack['base']}/library")
    page.wait_for_url("**/setup")
    assert not [url for url in visited if "/login" in url]
    context.close()


def _sentences() -> dict[str, str]:
    """每种语言挑一句别处不会出现的话，看脚本里有没有它就知道是不是这种语言的文字。

    压缩后的脚本会把 ü、é 这类字母写成转义，只取不含它们的最长一段。
    """
    sentences = {}
    for language in ("zh-Hans", "en", "de", "es"):
        path = theme.WEB / "locales" / language / "library.json"
        sentence = json.loads(path.read_text(encoding="utf-8"))["share"]["emptyHint"]
        sentences[language] = max(re.split(r"[\x80-\xff]", sentence), key=len)
    return sentences


def test_only_the_language_in_use_is_downloaded(stack, browser, admin):
    from playwright.sync_api import expect

    sentences = _sentences()
    context = browser.new_context(storage_state=admin.state, locale="en-US")
    page = context.new_page()
    scripts: set[str] = set()
    page.on("request", lambda r: scripts.add(r.url) if r.resource_type == "script" else None)

    def downloaded() -> set[str]:
        source = "".join(context.request.get(url).text() for url in scripts)
        return {language for language, sentence in sentences.items() if sentence in source}

    page.goto(f"{stack['base']}/settings/appearance", wait_until="domcontentloaded")
    languages = page.get_by_test_id("language-settings")
    expect(languages).to_be_visible()
    assert downloaded() == {"en"}

    page.evaluate("window.__sameDocument = true")
    languages.locator('input[value="de"]').check()
    expect(page.locator("html")).to_have_attribute("lang", "de")
    expect(page.get_by_role("heading", name="Darstellung und Sprache", exact=True)).to_be_visible()
    assert page.evaluate("window.__sameDocument") is True
    assert downloaded() == {"en", "de"}

    languages.locator('input[value="auto"]').check()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(languages.locator('input[value="auto"]')).to_be_enabled()
    context.close()


def test_unreachable_language_file_is_retried_slowly(stack, browser, admin, library):
    """断网或服务器正在重启时下载不到文字：不能一秒重试上千次，恢复后页面要自己好。"""
    from playwright.sync_api import expect

    page = browser.new_page(storage_state=admin.state, locale="en-US")
    english = _sentences()["en"]
    attempts, reachable = 0, False

    def serve(route) -> None:
        nonlocal attempts
        response = route.fetch()
        wanted = english in response.text()
        attempts += wanted
        if wanted and not reachable:
            route.abort()
        else:
            route.fulfill(response=response)

    page.route("**/_next/static/chunks/*.js", serve)
    page.goto(f"{stack['base']}/library", wait_until="domcontentloaded")
    page.wait_for_timeout(4_000)
    assert 2 <= attempts <= 4
    reachable = True
    expect(page.get_by_test_id(f"home-row-lib:{library}")).to_be_visible(timeout=10_000)
    page.close()


def test_hidden_pages_hold_no_connection(stack, browser, admin, library):
    context = browser.new_context(storage_state=admin.state)
    for _ in range(8):
        page = context.new_page()
        _Traffic(page).open(f"{stack['base']}/library/{library}")
        # Playwright 让每个标签页都以为自己在前台，切走时的变化要自己触发
        page.evaluate("""() => {
            Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
            document.dispatchEvent(new Event("visibilitychange"));
        }""")
    # 回到眼前：重新接上事件流，并补一份任务快照
    with page.expect_request("**/api/v1/jobs/stream"), page.expect_request("**/api/v1/jobs?*"):
        page.evaluate("""() => {
            delete document.hidden;
            document.dispatchEvent(new Event("visibilitychange"));
        }""")
    context.close()

    # 同一个标签页换着地址打开：离开的页面会留在往返缓存里，同样不能占着连接
    context = browser.new_context(storage_state=admin.state)
    traffic = _Traffic(context.new_page())
    for path in ("customize", "favorites", "kind/movie", "kind/tv", "collections", "manage") * 2:
        traffic.open(f"{stack['base']}/library/{path}")
    context.close()


def test_job_list_follows_the_stream_and_polls_only_without_it(stack, browser, admin, library):
    context = browser.new_context(storage_state=admin.state)

    def open_activity(*, stream: bool):
        """打开活动页，返回页面和此后发出的任务列表请求（一份快照是两个：活跃任务、最近历史）。"""
        page = context.new_page()
        page.clock.install()
        if not stream:
            page.route("**/api/v1/jobs/stream", lambda route: route.abort())
        traffic = _Traffic(page)
        traffic.open(f"{stack['base']}/activity")
        assert len([url for url in traffic.sent if "/api/v1/jobs?" in url]) == 2
        snapshots: list[str] = []
        page.on("request", lambda r: snapshots.append(r.url) if "/api/v1/jobs?" in r.url else None)
        return page, snapshots

    page, snapshots = open_activity(stream=True)
    page.clock.run_for(40_000)
    assert snapshots == []
    with page.expect_request("**/api/v1/jobs?*", timeout=5_000):
        assert context.request.post(f"{stack['base']}/api/v1/libraries/{library}/scan").ok
    page.close()

    page, snapshots = open_activity(stream=False)
    page.clock.run_for(16_000)
    assert len(snapshots) == 2
    context.close()
