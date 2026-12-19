"""全局加入日期在真实设置页切换，已有电影不重扫即可切换时间。"""

import re
from datetime import datetime

import pytest

from .test_other_library_browser import _wait_for
from .test_theme_device_class_browser import ADMIN, browser, stack  # noqa: F401

pytestmark = pytest.mark.integration


def test_added_date_settings(stack, browser, tmp_path):  # noqa: F811
    from playwright.sync_api import expect

    context = browser.new_context(locale="zh-CN")
    api = context.request
    assert api.post(f"{stack}/api/v1/auth/bootstrap", data=ADMIN).ok
    root = tmp_path / "movies"
    root.mkdir()
    (root / "某电影 (2020).mkv").write_bytes(b"movie")
    response = api.post(
        f"{stack}/api/v1/libraries",
        data={"name": "电影", "kind": "movie", "root_paths": [str(root)]},
    )
    assert response.ok, response.text()
    library_id = response.json()["data"]["id"]

    def added():
        url = f"{stack}/api/v1/libraries/{library_id}/items?sort=added_at"
        rows = api.get(url).json()["data"]
        return datetime.fromisoformat(rows[0]["added_at"]) if rows else None

    created = _wait_for(added, timeout=90, what="电影入库")
    page = context.new_page()
    page.set_default_timeout(30000)
    page.goto(f"{stack}/settings/scrape")
    card = page.get_by_role("button", name=re.compile("^新内容加入日期"))
    group = page.get_by_role("radiogroup", name="新内容加入日期")
    file_date, library_date = "使用文件创建日期", "使用首次入库日期"
    for width, before, after in [(1280, file_date, library_date), (390, library_date, file_date)]:
        page.set_viewport_size({"width": width, "height": 844})
        card.click()
        expect(group.get_by_role("radio", name=re.compile(f"^{before}"))).to_be_checked()
        expect(group.get_by_role("radio", name=re.compile(f"^{after}"))).not_to_be_checked()
        first, second = group.locator("label").evaluate_all(
            "labels => labels.map(label => label.getBoundingClientRect().toJSON())"
        )
        assert second["right"] <= width
        if width == 390:
            assert second["top"] >= first["bottom"]
        else:
            assert second["left"] >= first["right"]
        with page.expect_response(
            lambda r: r.url.endswith("/api/v1/scrape/config") and r.request.method == "PUT"
        ) as saved:
            group.get_by_text(after, exact=True).click()
        assert saved.value.ok
        assert saved.value.request.post_data_json == {
            "use_file_creation_time_for_date_added": after == file_date
        }
        if after == library_date:
            assert added() > created
        else:
            assert added() == created
        page.reload()
    context.close()
