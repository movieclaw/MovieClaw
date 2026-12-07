from unittest.mock import AsyncMock

import pytest
from movieclaw_sdk.jobs import JobRetry

from pan_deliver.delivery import _cleanup_failed_staging, _cleanup_staging, _publish
from pan_deliver.pan115 import Pan115Client, Pan115Entry


async def test_publish_waits_for_the_destination_to_show_the_directory():
    pan = AsyncMock(spec=Pan115Client)
    pan.find_entry.side_effect = [None, Pan115Entry("Tears of Steel (2012)", True, "20"), None]
    with pytest.raises(JobRetry) as error:
        await _publish(pan, "10", "Tears of Steel (2012)", "51", "20")
    assert error.value.code == "PUBLISH_PENDING"
    pan.move_files.assert_awaited_once_with(["20"], "10")


async def test_cleanup_leaves_a_nonempty_staging_container_in_place():
    pan = AsyncMock(spec=Pan115Client)
    pan.list_dir.return_value = [Pan115Entry("还在暂存的目录", True, "20")]
    await _cleanup_staging(pan, "51")
    pan.recycle_files.assert_not_awaited()


async def test_failed_cleanup_rejects_another_jobs_directory():
    pan = AsyncMock(spec=Pan115Client)
    pan.find_entry.side_effect = [
        Pan115Entry("_pan-deliver-staging", True, "50"),
        Pan115Entry("another-job", True, "51"),
    ]
    await _cleanup_failed_staging(pan, "51", "job-1")
    pan.recycle_files.assert_not_awaited()
