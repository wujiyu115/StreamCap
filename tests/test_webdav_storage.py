import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import webdav_storage as storage
from app.core.collection_downloads import CollectionDownloads
from app.core.collection_uploads import ArchiveError
from app.core.live_uploads import SCHEMA as LIVE_SCHEMA
from app.core.live_uploads import LiveUploads
from app.server.deps import get_current_user, get_services
from app.server.routers import settings


@pytest.fixture
def account(tmp_path, monkeypatch):
    path = tmp_path / 'config' / 'rclone-115.conf'
    path.parent.mkdir()
    path.write_text('[115]\ntype = webdav\nurl = https://example.com/dav\nvendor = rclone\n'
                    'user = old\npass = existing\n')
    monkeypatch.setattr(storage, 'rclone_env', lambda: {'LANG': 'C.UTF-8'})
    monkeypatch.setattr(storage.shutil, 'which', lambda _: '/usr/bin/rclone')
    monkeypatch.setattr(storage.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0, stdout=b'obscured\n'))
    data = storage.public_config(storage.read_config(path))
    return path, data


def request(data, **changes):
    fields = {key: value for key, value in data.items() if key != 'has_password'}
    fields.update(changes)
    return storage.StorageUpdate.model_validate(fields)


def test_save_keeps_unknown_settings_and_requires_password_on_endpoint_change(account):
    path, data = account
    with pytest.raises(storage.StorageError, match='storagePasswordRequired'):
        storage.save(path, request(data, url='https://other.example/dav/'))
    with pytest.raises(storage.StorageError, match='storagePasswordRequired'):
        storage.save(path, request(data, username='other'))
    with pytest.raises(storage.StorageError, match='settingsVersionMismatch'):
        storage.save(path, request(data, version='stale'))
    for changes in ({'collection_dir': '115:old'}, {'collection_dir': 'a//b'},
                    {'collection_dir': 'A', 'live_dir': 'a/b'}, {'collection_dir': 'x/y', 'live_dir': 'x'},
                    {'collection_dir': '..'}, {'url': 'https://u:p@example.com'}, {'username': 'a:b'},
                    {'password': 'line\nbreak'}):
        with pytest.raises(storage.StorageError, match='storageInvalid'):
            storage.save(path, request(data, **changes))
    result = storage.save(path, request(data, collection_dir='备份/收藏', verify=False, delete_local=True))
    assert result['delete_local'] is False
    assert result['collection_dir'] == '备份/收藏'
    assert result['has_password']
    assert result['username'] == 'old'
    saved = path.read_text()
    assert 'pass = existing' in saved
    assert 'vendor = rclone' in saved
    assert 'sc_delete_local = false' in path.read_text()
    assert not list(path.parent.glob(path.name + '.*'))


@pytest.mark.parametrize(('policy', 'checked', 'cleaned'), [
    ({}, True, True),
    ({'delete_local': False}, True, False),
    ({'verify': False, 'delete_local': True}, False, False),
])
def test_collection_policy_controls_readback_cleanup_and_flags(tmp_path, policy, checked, cleaned):
    path = tmp_path / 'config' / 'rclone-115.conf'
    path.parent.mkdir()
    path.write_text('[115]\ntype=webdav\nurl=https://example.com/dav\nvendor=rclone\n')
    manager = CollectionDownloads(tmp_path)
    worker = manager.uploads
    worker.storage = storage.public_config(storage.read_config(path))
    worker.storage.update(policy)
    file = tmp_path / '抖音收藏' / '作者' / '101' / '101.mp4'
    file.parent.mkdir(parents=True)
    file.write_bytes(b'video')
    manager.ledger.save(manager.job, (('101', '', '作者', 'video', 1, 123), [file]))
    calls = []

    async def transfer(command, *args, digest=None):
        calls.append((command, *args))
        if command == 'lsjson':
            return {'Size': 5}

    worker.rclone = transfer
    asyncio.run(worker.archive(worker._next()))
    assert file.exists() is not cleaned
    target = '115:抖音收藏/作者/101/101.mp4'
    assert calls[0][:4] == ('copyto', str(file), target, '--ignore-existing')
    assert calls[1:] == [('cat', target) if checked else ('lsjson', '--stat', target)]


def test_storage_routes_redact_password_and_lock_busy_queues(tmp_path, monkeypatch, account):
    path, data = account
    manager = CollectionDownloads(tmp_path)
    db = manager.ledger.connect()
    db.executescript(LIVE_SCHEMA)
    db.commit()
    db.close()
    worker = manager.uploads
    worker.config = path
    worker.storage = data
    live = SimpleNamespace(lock=asyncio.Lock(), current=None, scanning=False, storage=data)
    services = SimpleNamespace(collections=SimpleNamespace(uploads=worker), live_uploads=live)
    app = FastAPI()
    app.include_router(settings.router)
    app.dependency_overrides[get_current_user] = lambda: 'admin'
    app.dependency_overrides[get_services] = lambda: services
    client = TestClient(app)
    initial = client.get('/api/settings/storage').json()
    assert initial['has_password'] is True
    assert 'existing' not in str(initial)
    assert 'obscured' not in str(initial)
    data = {key: value for key, value in initial.items() if key != 'has_password'}
    bad = client.post('/api/settings/storage/test', json={**data, 'password': 'TOP_SECRET', 'verify': 'bad'})
    assert bad.status_code == 400
    assert 'TOP_SECRET' not in bad.text
    changed = client.put('/api/settings/storage', json={**data, 'url': 'https://new.example/dav/'})
    assert changed.json()['detail'] == 'err.storagePasswordRequired'

    monkeypatch.setattr(storage, 'probe', lambda *_: None)
    assert client.post('/api/settings/storage/test', json=data).status_code == 200
    live.scanning = True
    assert client.put('/api/settings/storage', json=data).status_code == 409
    live.scanning = False
    worker.current = {'id': '101'}
    assert client.put('/api/settings/storage', json=data).status_code == 409
    worker.current = None
    response = client.put('/api/settings/storage', json={**data, 'live_dir': '备份/直播'})
    assert response.status_code == 200
    assert response.json()['live_dir'] == '备份/直播'
    assert worker.storage['live_dir'] == '备份/直播'
    assert live.storage['live_dir'] == '备份/直播'
    assert worker.ready()
    assert 'pass = existing' in path.read_text()
    db = manager.ledger.connect()
    db.execute("INSERT INTO live_uploads(id,size,mtime,inode,digest) VALUES ('file',1,1,1,'hash')")
    db.commit()
    db.close()
    assert client.put('/api/settings/storage', json=data).json()['detail'] == 'err.storageBusy'


def test_live_skips_cleanup_and_receipt_when_deleting_disabled(tmp_path):
    path = tmp_path / 'config' / 'rclone-115.conf'
    path.parent.mkdir()
    path.write_text('[115]\ntype=webdav\nurl=https://example.com/dav\nvendor=rclone\nsc_verify=false\nsc_delete_local=true\n')
    services = SimpleNamespace(
        settings_config=SimpleNamespace(get_video_save_path=lambda: str(tmp_path)),
        recording_manager=SimpleNamespace(recordings=[]),
        pose_task_manager=SimpleNamespace(active_files=set),
        upload_manager=SimpleNamespace(active_files=set),
        collections=CollectionDownloads(tmp_path, SimpleNamespace(user_config={})),
    )
    live = LiveUploads(services)
    assert live.storage['verify'] is False
    assert live.storage['delete_local'] is False
    file = tmp_path / '抖音直播' / 'a.mp4'
    file.parent.mkdir()
    file.write_bytes(b'video')
    live.root = str(file.parent)
    live._replace_batch(live.root, [('a.mp4', 5, file.stat().st_mtime_ns, file.stat().st_ino)], 0)
    calls = []

    remote_size = 4

    async def transfer(command, *args, digest=None):
        calls.append((command, *args))
        if command == 'lsjson':
            return {'Size': remote_size}

    live.rclone = transfer
    with pytest.raises(ArchiveError, match='verification'):
        asyncio.run(live.archive(live._next()))
    assert file.exists()
    assert calls[0][:4] == ('copyto', str(file), '115:抖音直播/a.mp4', '--ignore-existing')
    assert calls[1] == ('lsjson', '--stat', '115:抖音直播/a.mp4')
    remote_size = 5
    asyncio.run(live.archive(live._next()))
    assert file.exists()
    assert live._next()['digest'] is None


@pytest.mark.parametrize('failure', ['cat', 'deletefile'])
def test_probe_cleanup_and_no_persistence(account, monkeypatch, failure):
    path, data = account
    original = path.read_bytes()
    commands = []

    def run(args, **kwargs):
        command = args[7]
        commands.append(command)
        output = b'{"Size":64}' if command == 'lsjson' else b''
        return SimpleNamespace(returncode=int(command == failure), stdout=output)

    monkeypatch.setattr(storage.subprocess, 'run', run)
    error = 'storageCleanupFailed' if failure == 'deletefile' else 'storageTestFailed'
    with pytest.raises(storage.StorageError, match=error):
        storage.probe(path, request(data, live_dir='new'))
    assert commands[-1] == 'deletefile'
    assert path.read_bytes() == original
    assert not list(path.parent.glob(path.name + '.*'))
