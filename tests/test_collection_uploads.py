import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core import collection_uploads as uploads
from app.core.collection_downloads import CollectionDownloads, NotificationService


@pytest.mark.parametrize(('author', 'folder'), [
    ('🍑小桃子', '🍑小桃子'), ('../A/B\\C', 'A_B_C'), ('..', '未知博主'), ('', '未知博主'),
    ('123', '博主_123'), ('CON', '博主_CON'), ('a\x00b', 'a_b'), ('🎂' * 100, '🎂' * 60),
])
def test_author_folder(author, folder):
    assert uploads.author_folder(author) == folder


def enqueue(manager, root, ident='101', names=('101.mp4',), legacy=False):
    folder = root / '抖音收藏' / ('' if legacy else 'Author') / ident
    folder.mkdir(parents=True)
    paths = [folder / name for name in names]
    for path in paths:
        path.write_bytes(path.name.encode())
    item = ident, 'Demo', 'Author', 'images' if len(paths) > 1 else 'video', len(paths), 123
    manager.ledger.save(manager.job, (item, paths))
    manager.uploads.wake.set()
    return paths


async def wait_until(predicate):
    for _ in range(300):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError('Timed out waiting for collection worker')


def test_sequential_gallery_cleanup_and_independent_history(tmp_path, monkeypatch):
    async def run():
        manager = CollectionDownloads(tmp_path)
        worker = manager.uploads
        monkeypatch.setattr(worker, 'ready', lambda: True)
        paths = enqueue(manager, tmp_path, '123', ('001.png', '002.png'))
        keep = paths[0].parent / 'notes.txt'
        keep.write_text('do not archive')
        paths += enqueue(manager, tmp_path, '456', ('456.mp4',), legacy=True)
        calls = []

        async def fake_rclone(command, *args, digest=None):
            if len(calls) < 4:
                assert paths[0].exists()
            calls.append((command, args[0] if digest else args[1]))

        monkeypatch.setattr(worker, 'rclone', fake_rclone)
        assert (await manager.status(0, 10))['upload']['state'] == 'disabled'
        assert await worker.action('enable')
        assert not await worker.action('enable')
        await wait_until(lambda: worker._next() is None)
        await manager.shutdown()
        assert calls == [(cmd, f'115:抖音收藏/Author/{p.parent.name}/{p.name}')
                         for p in paths for cmd in ('copyto', 'cat')]
        assert not any(p.exists() for p in paths)
        assert keep.exists()
        restarted = CollectionDownloads(tmp_path)
        status = await restarted.status(0, 20)
        assert status['total'] == 2
        assert status['upload']['uploaded'] == 2
        assert status['upload']['pending'] == 0
        assert status['upload']['state'] == 'idle'
        assert restarted.ledger.completed(['123', '456']) == {'123', '456'}
        assert all(item['upload_status'] == 'uploaded' for item in status['history'])

    asyncio.run(run())


def test_three_errors_pause_once_notify_and_resume_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(uploads, 'RETRY_DELAYS', (0, 0))
    monkeypatch.setattr(uploads.CollectionUploads, 'ready', lambda self: True)
    bark = AsyncMock()
    monkeypatch.setattr(NotificationService, 'send_to_bark', bark)
    settings = SimpleNamespace(user_config={'bark_enabled': True, 'bark_webhook_url': 'test-only'})

    async def run():
        manager = CollectionDownloads(tmp_path, settings)
        worker = manager.uploads
        files = enqueue(manager, tmp_path, '99', ('001.jpg', '002.jpg'))
        files += enqueue(manager, tmp_path)
        calls = []

        async def reject_second(command, *args, digest=None):
            if digest and args[0].endswith('002.jpg'):
                calls.append(command)
                raise uploads.ArchiveError('verification')

        monkeypatch.setattr(worker, 'rclone', reject_second)
        assert await worker.action('enable')
        await asyncio.wait_for(worker.task, 5)
        assert calls == ['cat'] * 3
        status = await manager.status(0, 10)
        assert status['upload']['state'] == 'paused'
        assert status['upload']['attempts'] == 3
        assert status['upload']['pending'] == 2
        assert status['history'][-1]['upload_status'] == 'failed'
        assert all(p.exists() for p in files)
        bark.assert_awaited_once()
        assert '校验' in bark.await_args.kwargs['content']
        restarted = CollectionDownloads(tmp_path, settings)
        worker = restarted.uploads
        worker.start()
        assert worker.task is None
        monkeypatch.setattr(worker, 'rclone', AsyncMock())
        assert await worker.action('resume')
        await wait_until(lambda: worker._next() is None)
        await restarted.shutdown()
        assert not any(p.exists() for p in files)
        bark.assert_awaited_once()

    asyncio.run(run())


def test_restart_during_cleanup_never_deletes_changed_or_unrelated_files(tmp_path):
    async def run():
        manager = CollectionDownloads(tmp_path)
        first, second = enqueue(manager, tmp_path, '222', ('001.png', '002.png'))
        manager.uploads._verified('222')
        first.unlink()
        second.write_bytes(b'new.png')
        worker = CollectionDownloads(tmp_path).uploads
        row = worker._next()
        with pytest.raises(uploads.ArchiveError, match='local'):
            await worker.archive(row)
        assert second.read_bytes() == b'new.png'
        second.write_bytes(b'002.png')
        await worker.archive(row)
        assert not second.exists()

    asyncio.run(run())


def test_manual_pause_drains_current_only_and_bark_disabled(tmp_path, monkeypatch):
    async def run():
        manager = CollectionDownloads(tmp_path)
        worker = manager.uploads
        monkeypatch.setattr(worker, 'ready', lambda: True)
        first, = enqueue(manager, tmp_path)
        second, = enqueue(manager, tmp_path, '102', ('102.mp4',))
        started, release = asyncio.Event(), asyncio.Event()

        async def transfer(*args, **kwargs):
            started.set()
            await release.wait()

        monkeypatch.setattr(worker, 'rclone', transfer)
        assert await worker.action('enable')
        await asyncio.wait_for(started.wait(), 3)
        assert await worker.action('pause')
        release.set()
        await asyncio.wait_for(worker.task, 3)
        assert not first.exists()
        assert second.exists()
        assert worker.control['state'] == 'paused'
        assert worker.control['reason'] == 'manual'
        assert worker._next()['id'] == '102'
        bark = AsyncMock()
        monkeypatch.setattr(NotificationService, 'send_to_bark', bark)
        await manager.notify_pause('network')
        bark.assert_not_called()

    asyncio.run(run())
