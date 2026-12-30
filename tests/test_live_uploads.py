import asyncio
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core import collection_uploads, live_uploads
from app.core.collection_downloads import CollectionDownloads
from app.core.collection_uploads import ArchiveError
from app.core.live_uploads import LiveUploads


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / '抖音直播'
    root.mkdir()
    services = SimpleNamespace(
        settings_config=SimpleNamespace(get_video_save_path=lambda: str(tmp_path)),
        collections=CollectionDownloads(tmp_path),
        recording_manager=SimpleNamespace(recordings=[]),
        pose_task_manager=SimpleNamespace(active_files=set),
        upload_manager=SimpleNamespace(active_files=set),
    )
    services.collections.notify_pause = AsyncMock()
    monkeypatch.setattr(live_uploads.file_watch, 'MTIME_SAMPLE_INTERVAL', 0.01)
    monkeypatch.setattr(live_uploads.file_watch, '_has_open_handle', lambda p: p.endswith('open.mp4'))
    monkeypatch.setattr(LiveUploads, 'ready', lambda self: True)
    monkeypatch.setattr(collection_uploads, 'RETRY_DELAYS', (0, 0))
    return root, services


def recording(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'test data')
    old = time.time() - 120
    os.utime(path, (old, old))
    return path


def test_one_manual_batch_skips_busy_and_keeps_subfolders(setup):
    root, services = setup
    first = recording(root / '主播 1/日期/a.mp4')
    second = recording(root / '主播 2/a.mp4')
    excluded = [recording(root / name) for name in (
        'open.mp4', 'pending.mp4', 'pose.mp4', '.DS_Store', 'live_001.mp4', 'x.part', 'x.faststart.mp4',
    )]
    outside = recording(root.parent / '抖音收藏/101/101.mp4')
    (root / 'link.mp4').symlink_to(outside)
    (root / 'alias').symlink_to(outside.parent)
    (root / 'recent.mp4').write_bytes(b'new')
    services.pose_task_manager.active_files = lambda: {str(root / 'pose.mp4')}
    services.upload_manager.active_files = lambda: {str(root / 'pending.mp4')}
    services.recording_manager.recordings.append(SimpleNamespace(
        is_recording=True, current_output_file=str(root / 'live_%03d.mp4')))
    queue = LiveUploads(services)
    calls = []

    async def transfer(command, *args, digest=None):
        calls.append((command, args[0] if digest else args[1]))
        if len(calls) == 1:
            recording(root / 'arrived-later.mp4')
            assert not await queue.action('start')

    async def run():
        queue.rclone = transfer
        assert queue.task is None
        assert not await queue.action('resume')
        assert await queue.action('start')
        assert not await queue.action('start')
        await asyncio.wait_for(queue.task, 5)
        status = await queue.status()
        assert status['state'] == 'idle'
        assert status['uploaded'] == 2
        assert status['pending'] == 0
        assert status['skipped'] == 9
        assert (await services.collections.status(0, 20))['upload']['state'] == 'disabled'
        assert (await services.collections.status(0, 20))['total'] == 0
        assert calls == [(cmd, '115:抖音直播/' + rel) for rel in ('主播 1/日期/a.mp4', '主播 2/a.mp4')
                         for cmd in ('copyto', 'cat')]
        assert not first.exists()
        assert not second.exists()
        assert all(path.exists() for path in excluded)
        assert outside.exists()
        assert (root / 'arrived-later.mp4').exists()
        assert (root / 'recent.mp4').exists()
        assert not await queue.action('pause')

    asyncio.run(run())


def test_three_failures_preserve_source_and_resume_manually(setup):
    root, services = setup
    original = recording(root / 'stream.mp4')
    queue = LiveUploads(services)

    async def run():
        queue.rclone = AsyncMock(side_effect=ArchiveError('transfer'))
        assert await queue.action('start')
        await asyncio.wait_for(queue.task, 5)
        assert queue.rclone.await_count == 3
        status = await queue.status()
        assert status['state'] == 'paused'
        assert status['attempts'] == 3
        assert original.exists()
        services.collections.notify_pause.assert_awaited_once_with('transfer', live=True, upload=True)
        resumed = LiveUploads(services)
        assert resumed.task is None
        resumed.rclone = AsyncMock()
        assert await resumed.action('resume')
        await asyncio.wait_for(resumed.task, 5)
        assert not original.exists()
        assert (await resumed.status())['uploaded'] == 1

    asyncio.run(run())


def test_changed_file_after_copy_survives_and_rescan_needs_a_click(setup):
    root, services = setup
    path = recording(root / 'x.mp4')
    queue = LiveUploads(services)

    async def replace_source(command, *args, **kwargs):
        if command == 'cat':
            path.write_bytes(b'replaced')

    async def run():
        queue.rclone = replace_source
        await queue.action('start')
        await queue.task
        assert (await queue.status())['state'] == 'paused'
        assert path.read_bytes() == b'replaced'
        assert await queue.action('start')
        await queue.task
        assert (await queue.status())['pending'] == 0
        assert path.exists()

    asyncio.run(run())


def test_restart_or_manual_pause_never_starts_next_file(setup):
    root, services = setup
    first = recording(root / 'a.mp4')
    second = recording(root / 'b.mp4')

    async def run():
        queue = LiveUploads(services)
        started = asyncio.Event()

        async def hold(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        queue.rclone = hold
        await queue.action('start')
        await asyncio.wait_for(started.wait(), 3)
        await queue.shutdown()
        restarted = LiveUploads(services)
        assert (await restarted.status())['reason'] == 'interrupted'
        assert first.exists()

        async def pause(*args, **kwargs):
            if args[0] == 'copyto':
                assert await restarted.action('pause')

        restarted.rclone = pause
        assert await restarted.action('resume')
        await asyncio.wait_for(restarted.task, 3)
        assert not first.exists()
        assert second.exists()
        assert (await restarted.status())['reason'] == 'manual'
        services.collections.notify_pause.assert_not_called()

    asyncio.run(run())
