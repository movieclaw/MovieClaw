"""全局加入日期设置同时控制列表排序和展示，台账本身的入账时间保持不变。"""

from datetime import datetime

from sqlalchemy import func

from movieclaw_api.services.scrape_config import current_scrape_setting
from movieclaw_db.models import LibraryFile


def added_at_expr():
    if current_scrape_setting().use_file_creation_time_for_date_added:
        return func.coalesce(LibraryFile.file_created_at, LibraryFile.created_at)
    return LibraryFile.created_at


def file_added_at(file: LibraryFile) -> datetime:
    if (
        file.file_created_at is not None
        and current_scrape_setting().use_file_creation_time_for_date_added
    ):
        return file.file_created_at
    return file.created_at
