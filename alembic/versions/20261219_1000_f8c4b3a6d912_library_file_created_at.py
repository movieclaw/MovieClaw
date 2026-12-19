"""媒体库支持按文件创建时间排序，已有记录由下次整库扫描补齐。"""

import sqlalchemy as sa
from alembic import op

revision = "f8c4b3a6d912"
down_revision = "c4e8a1d7f293"
branch_labels = None
depends_on = None

_INDEX = "ix_library_file_browse_unit"
_COLUMNS = [
    "library_id",
    "state",
    "media_item_id",
    "season_number",
    "episode_number",
    "created_at",
    "unidentified_code",
]


def upgrade() -> None:
    # 兼容已经提前补齐文件时间的预览版。
    columns = sa.inspect(op.get_bind()).get_columns("library_file")
    if not any(column["name"] == "file_created_at" for column in columns):
        op.add_column("library_file", sa.Column("file_created_at", sa.DateTime(), nullable=True))
    op.drop_index(_INDEX, table_name="library_file")
    op.create_index(_INDEX, "library_file", [*_COLUMNS, "file_created_at"])
    # 不在启动迁移里访问媒体盘。让下一轮定期对账也能遍历未发生变化的媒体目录。
    op.execute("UPDATE library SET dir_snapshot_full_at = NULL")


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="library_file")
    op.create_index(_INDEX, "library_file", _COLUMNS)
    op.drop_column("library_file", "file_created_at")
