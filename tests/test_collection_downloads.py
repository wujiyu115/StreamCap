import asyncio
import json
import sys
import threading
import types
from contextlib import asynccontextmanager

import httpx
import pytest

from app.core import collection_downloads as downloads
from app.core.platforms import douyin_collections as collect

COOKIE = 'sessionid=test'
REAL_CLIENT = httpx.AsyncClient


def page(ids, cursor=0, has_more=1, owner='42'):
    items = []
    for id in ids:
        if id.startswith('2'):
            image = {'url_list': [f'https://p3.douyinpic.com/{id}.webp']}
            items.append({'aweme_id': id[3:], 'desc': id, 'images': [image], 'author': {'nickname': '作者'}})
        else:
            items.append({'aweme_id': id, 'desc': id, 'author': {'nickname': '作者'},
                          'video': {'play_addr': {'url_list': [f'https://v95.douyinvod.com/{id}.mp4']}}})
    return json.dumps({'status_code': 0, 'aweme_list': items, 'cursor': cursor,
                       'has_more': has_more, 'uid': owner})


def config(tmp_path):
    class Settings:
        def get_video_save_path(self):
            return str(tmp_path / 'media')

    return Settings()


class Manager:
    def __init__(self):
        @asynccontextmanager
        async def slot(key, priority=False):
            self.calls.append((key, priority))
            yield

        self.calls = []
        self.platform_slot = slot


def services(tmp_path):
    class Services:
        settings_config = config(tmp_path)
        recording_manager = Manager()

        @staticmethod
        def run_coro(coro):
            return asyncio.ensure_future(coro)

    return Services()


@pytest.mark.parametrize(('status', 'body', 'reason'), [
    (403, '{}', 'rate_limited'), (401, '{}', 'login_required'),
    (200, '<html>', 'rate_limited'), (200, '[]', 'invalid_response'),
    (200, json.dumps({'status_code': 8}), 'login_required'),
    (200, json.dumps({'status_code': 5}), 'rate_limited'),
    (200, json.dumps({'status_code': 0, 'verify_ticket': 'x'}), 'rate_limited'),
    (200, json.dumps({'status_code': 0, 'aweme_list': [], 'has_more': 1, 'cursor': 0, 'uid': 1}), 'invalid_response'),
    (200, json.dumps({'status_code': 0, 'aweme_list': [], 'has_more': 0, 'cursor': 0, 'uid': 0}), 'login_required'),
    (500, '{}', 'network'),
])
def test_parse_rejects_unsafe_responses(status, body, reason):
    with pytest.raises(collect.CollectionPausedError) as err:
        collect.parse_page(status, body, '6')
    assert str(err.value) == reason


def test_parse_preserves_cursor_as_text():
    owner, items, cursor = collect.parse_page(200, page(['201'], 1970000000000000000), '0')
    assert owner == '42'
    assert cursor == '1970000000000000000'
    assert collect.parse_page(200, page([], 0, 0), '6')[2] is None


def test_media_urls_only_allows_media_hosts():
    assert collect.media_urls({'video': {'play_addr': {'url_list': ['http://v95.douyinvod.com/a.mp4']}}}) == [
        'https://v95.douyinvod.com/a.mp4']
    assert not collect.media_urls({'images': [{'url_list': ['https://evil.example/a.jpg']}]})
    assert not collect.media_urls({'images': [{}]})


def test_extension_from_bytes():
    assert downloads.extension(b'\x00\x00\x00\x20ftypisom.mp4', False) == '.mp4'
    assert downloads.extension(b'\x00\x00\x00\x20ftypheic.jpg', True) == '.heic'
    assert downloads.extension(b'RIFFxxxxWEBP', True) == '.webp'
    with pytest.raises(ValueError):
        downloads.extension(b'not a media file', True)


def run_sync(coro):
    return asyncio.run(coro)


def execute(manager, action, svc, cookie=COOKIE):
    async def go():
        ok = manager.action(action, svc, cookie, None)
        if ok and manager.task is not None:
            await manager.task
        return ok
    return run_sync(go())


def setup(tmp_path, monkeypatch, pages, handler=None, cookie=COOKIE):
    calls = iter(pages)
    requests = []

    @asynccontextmanager
    async def fake_pages(actual_cookie, proxy):
        assert actual_cookie == cookie

        async def fetch(cursor):
            requests.append(cursor)
            return await calls_cursor(cursor)

        yield fetch

    def item(id):
        if id == '301':
            return {'aweme_id': id, 'desc': id, 'author': {'nickname': '作者'},
                    'images': [{'url_list': [f'https://p3.douyinpic.com/301/{i}.webp']} for i in (1, 2, 3)]}
        if id.startswith('2'):
            return {'aweme_id': id, 'desc': id, 'author': {'nickname': '作者'},
                    'images': [{'url_list': [f'https://p3.douyinpic.com/{id}.webp']}]}
        return {'aweme_id': id, 'desc': id, 'author': {'nickname': '作者'},
                'video': {'play_addr': {'url_list': [f'https://v95.douyinvod.com/{id}.mp4']}}}

    async def calls_cursor(cursor):
        value = next(calls)
        if isinstance(value, Exception):
            raise value
        return '42', [item(id) for id in value], None if value is pages[-1] else '123'

    monkeypatch.setattr(downloads, 'collection_pages', fake_pages)
    default = (200, b'\x00\x00\x00\x20ftypisom-video')
    incoming = []
    media = {}

    async def get_media(request):
        incoming.append(str(request.url))
        value = media.get(str(request.url), default)
        if isinstance(value, Exception):
            raise value
        if value is default:
            body = b'RIFFxxxxWEBP' if request.url.path.endswith('.webp') else default[1]
        else:
            body = value[1]
        return httpx.Response(value[0], content=body, headers={'content-length': str(len(body))})


    async def respond(request):
        return handler(request)

    def client(**kwargs):
        return REAL_CLIENT(transport=httpx.MockTransport(respond if handler else get_media), **kwargs)

    monkeypatch.setattr(downloads.httpx, 'AsyncClient', client)
    manager = downloads.CollectionDownloads(str(tmp_path))
    manager.pace = lambda seconds: asyncio.sleep(0)
    manager.delays = []

    async def wait(seconds):
        manager.delays.append(seconds)

    manager._wait = wait
    manager.requests = requests
    manager.notified = []

    async def notify_pause(reason):
        manager.notified.append(reason)

    manager.notify_pause = notify_pause
    return manager, services(tmp_path), incoming, media


def test_auto_incremental_survives_restart_respects_baseline_and_no_overlap(tmp_path, monkeypatch):
    first, svc, _, _ = setup(tmp_path, monkeypatch, [['101']])
    assert execute(first, 'full', svc)
    assert not first.schedule['enabled']
    run_sync(first.set_schedule(True, 15))
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['102', '101']])
    svc.settings_config.get_cookies_value = lambda _: COOKIE
    svc.settings_config.user_config = {}

    async def check():
        manager.start_schedule(svc)
        status = await manager.status(0, 20)
        assert status['schedule']['interval_minutes'] == 15
        assert status['schedule']['next_at'] == manager.schedule['configured_at'] + 900
        manager._timer.cancel()
        manager._auto_start()
        assert not manager.action('incremental', svc, COOKIE, None)
        assert manager.next_at() == 0
        await manager.task
        assert manager.job['mode'] == 'incremental'
        assert manager.job['downloaded'] == 1
        assert manager.ledger.baseline('42') == '102'
        assert manager.next_at() == manager.job['finished_at'] + 900
        await manager.set_schedule(False, 15)
        assert manager.next_at() == 0
        assert manager._timer is None
        await manager.shutdown()

    run_sync(check())
    assert not downloads.CollectionDownloads(tmp_path).schedule['enabled']


@pytest.mark.parametrize('reason', ['rate_limited', 'login_required', 'manual', 'storage', 'invalid_response'])
def test_auto_pause_is_sticky_even_after_restart(tmp_path, monkeypatch, reason):
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [collect.CollectionPausedError(reason)])
    svc.settings_config.get_cookies_value = lambda _: COOKIE
    svc.settings_config.user_config = {}

    async def check():
        await manager.set_schedule(True, 5)
        manager.schedule['configured_at'] = 0
        manager.start_schedule(svc)
        while manager.task is None:
            await asyncio.sleep(0)
        await manager.task
        assert manager.job['reason'] == reason
        assert manager.next_at() == 0
        assert manager._timer is None
        await manager.shutdown()
        restarted = downloads.CollectionDownloads(tmp_path)
        restarted.start_schedule(svc)
        await restarted.set_schedule(True, 10)
        assert restarted.next_at() == 0
        assert restarted._timer is None
        assert restarted.task is None
        await restarted.shutdown()

    run_sync(asyncio.wait_for(check(), timeout=5))
    assert manager.requests == ['0']


def test_auto_network_resumes_same_cursor_but_never_resumes_manual_task(tmp_path, monkeypatch):
    failure = collect.CollectionPausedError('network')
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['101'], *([failure] * 4), ['102']])
    svc.settings_config.get_cookies_value = lambda _: COOKIE
    svc.settings_config.user_config = {}

    async def check():
        manager.start_schedule(svc)
        await manager.set_schedule(True, 5)
        manager._timer.cancel()
        manager._auto_start()
        await manager.task
        assert manager.job['reason'] == 'network'
        assert manager.delays == [10, 30, 60]
        assert manager.next_at() == manager.job['finished_at'] + 300
        manager._timer.cancel()
        manager._auto_start()
        await manager.task
        assert manager.job['state'] == 'completed'
        assert manager.job['downloaded'] == 2
        assert manager.requests == ['0'] + ['123'] * 5
        manager.job.update(state='paused', reason='network', automatic=False)
        assert manager.next_at() == 0
        await manager.shutdown()

    run_sync(check())


def test_history_survives_deletion_and_incremental_stops_at_baseline(tmp_path, monkeypatch):
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['101', '201']])
    assert execute(manager, 'full', svc)
    status = run_sync(manager.status(0, 20))
    assert status['state'] == 'completed'
    assert status['downloaded'] == 2
    assert status['failed'] == 0
    assert len(status['history']) == 2
    assert status['total'] == 2
    video = tmp_path / 'media' / '抖音收藏' / '作者' / '101' / '101.mp4'
    photo = tmp_path / 'media' / '抖音收藏' / '作者' / '201' / '001.webp'
    assert video.is_file()
    assert photo.is_file()
    assert list(video.parent.glob('*.part')) == []

    video.unlink()
    photo.unlink()
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['102', '101']])
    execute(manager, 'incremental', svc)
    status = run_sync(manager.status(0, 20))
    assert status['downloaded'] == 1
    assert status['skipped'] == 0
    assert status['total'] == 3
    assert status['history'][0]['id'] == '102'
    assert not video.exists()  # uploaded and deleted file is not downloaded again
    assert run_sync(manager.status(1, 20))['history'][0]['id'] == '201'
    assert manager.ledger.baseline('42') == '102'


def test_media_retries_only_failed_photo_and_redacts_network_log(tmp_path, monkeypatch):
    paths, logs = [], []
    monkeypatch.setattr(downloads.logger, 'warning', logs.append)

    def respond(request):
        paths.append(request.url.path)
        if request.url.path.endswith('/2.webp'):
            attempt = paths.count(request.url.path)
            if attempt == 1:
                raise httpx.ReadTimeout('https://example.com/?token=SECRET')
            if attempt == 2:
                return httpx.Response(503)
            if attempt == 3:
                return httpx.Response(200, content=b'RIFFxxxxWEBP', headers={'Content-Length': '99'})
        return httpx.Response(200, content=b'RIFFxxxxWEBP')

    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['301']], handler=respond)
    execute(manager, 'full', svc)
    assert manager.delays == [10, 30, 60]
    assert paths == ['/301/1.webp'] + ['/301/2.webp'] * 4 + ['/301/3.webp']
    assert manager.job['downloaded'] == 1
    assert not manager.notified
    assert len(logs) == 3
    assert 'ReadTimeout' in logs[0]
    assert '503' in logs[1]
    assert '12/99' in logs[2]
    assert all('part=2/3' in msg and 'SECRET' not in msg and 'https://' not in msg for msg in logs)


@pytest.mark.parametrize(('status', 'reason'), [(401, 'login_required'), (403, 'rate_limited'), (429, 'rate_limited')])
def test_media_restrictions_do_not_retry(tmp_path, monkeypatch, status, reason):
    manager, svc, incoming, media = setup(tmp_path, monkeypatch, [['201']])
    media['https://p3.douyinpic.com/201.webp'] = (status, b'')
    execute(manager, 'full', svc)
    assert len(incoming) == 1
    assert manager.delays == []
    assert manager.notified == [reason]


def test_pause_interrupts_network_backoff(tmp_path, monkeypatch):
    waiting = asyncio.Event()
    manager, svc, incoming, media = setup(tmp_path, monkeypatch, [['201']])
    media['https://p3.douyinpic.com/201.webp'] = httpx.ReadError('reset')

    async def wait(seconds):
        waiting.set()
        await downloads.CollectionDownloads._wait(manager, seconds)

    manager._wait = wait

    async def run():
        assert manager.action('full', svc, COOKIE, None)
        await asyncio.wait_for(waiting.wait(), 2)
        assert manager.action('pause', svc, COOKIE, None)
        await asyncio.wait_for(manager.task, 1)

    run_sync(run())
    assert manager.job['reason'] == 'manual'
    assert manager.notified == []
    assert len(incoming) == 1


def test_page_retries_use_same_cursor_and_platform_slot(tmp_path, monkeypatch):
    manager, svc, incoming, _ = setup(tmp_path, monkeypatch, [
        ['101'], collect.CollectionPausedError('network'), ['102'], httpx.ConnectError('offline'), ['103'],
    ])
    execute(manager, 'full', svc)
    assert manager.requests == ['0', '123', '123', '123', '123']
    assert manager.delays == [10, 10]
    assert len(svc.recording_manager.calls) == 5
    assert len(incoming) == manager.job['downloaded'] == 3
    assert manager.job['state'] == 'completed'
    assert manager.notified == []


def test_gallery_resume_keeps_completed_part_and_removes_partial_file(tmp_path, monkeypatch):
    photo = tmp_path / 'media' / '抖音收藏' / '作者' / '201' / '001.webp'
    manager, svc, incoming, media = setup(
        tmp_path, monkeypatch, [['201'], ['201']],
        handler=lambda _: httpx.Response(200, content=b'RIFFxxxxWEBP', headers={'content-length': '999'}),
    )
    execute(manager, 'full', svc)
    assert manager.job['state'] == 'paused'
    assert manager.job['reason'] == 'network'
    assert manager.notified == ['network']
    assert manager.delays == [10, 30, 60]
    assert not photo.exists()
    assert not list(photo.parent.glob('*.part'))

    manager.task = None
    manager, svc, incoming, media = setup(tmp_path, monkeypatch, [['201']])
    assert execute(manager, 'resume', svc)
    assert photo.read_bytes() == b'RIFFxxxxWEBP'
    assert manager.notified == []
    assert run_sync(manager.status(0, 20))['downloaded'] == 1


def test_manual_pause_leaves_no_partial_file_and_is_resumable(tmp_path, monkeypatch):
    holder = {}

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'\x00\x00\x00\x20ftypisom'
            holder['manager'].stop.set()
            yield b'video'

        async def aclose(self):
            pass

    manager, svc, incoming, media = setup(
        tmp_path, monkeypatch, [['101'], ['101']],
        handler=lambda _: httpx.Response(200, stream=SlowStream(), headers={'content-length': '13'}),
    )
    holder['manager'] = manager
    execute(manager, 'full', svc)
    video = tmp_path / 'media' / '抖音收藏' / '作者' / '101' / '101.mp4'
    assert manager.job['state'] == 'paused'
    assert manager.job['reason'] == 'manual'
    assert manager.notified == []
    assert not video.exists()
    assert not list(video.parent.glob('*.part'))

    manager, svc, incoming, media = setup(tmp_path, monkeypatch, [['101']])
    assert execute(manager, 'resume', svc)
    assert manager.job['state'] == 'completed'
    assert video.is_file()
    assert manager.notified == []


def test_missing_media_marks_failed_and_keeps_old_baseline(tmp_path, monkeypatch):
    def missing_first(request):
        if request.url.path == '/101.mp4':
            return httpx.Response(404)
        body = b'\x00\x00\x00\x20ftypisom-video'
        return httpx.Response(200, content=body, headers={'content-length': str(len(body))})

    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['101', '102']], handler=missing_first)
    execute(manager, 'full', svc)
    status = run_sync(manager.status(0, 20))
    assert status['state'] == 'completed'
    assert status['failed'] == 1
    assert status['downloaded'] == 1
    assert status['total'] == 1
    assert manager.ledger.baseline('42') == ''
    assert not (tmp_path / 'media' / '抖音收藏' / '作者' / '101').exists()

    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['101', '102']])
    execute(manager, 'incremental', svc)
    status = run_sync(manager.status(0, 20))
    assert status['downloaded'] == 1
    assert status['skipped'] == 1
    assert status['total'] == 2
    assert manager.ledger.baseline('42') == '101'


def test_gallery_records_completed_images_before_resume(tmp_path, monkeypatch):
    first = 'https://p3.douyinpic.com/301/1.webp'
    second = 'https://p3.douyinpic.com/301/2.webp'
    third = 'https://p3.douyinpic.com/301/3.webp'
    manager, svc, _, media = setup(tmp_path, monkeypatch, [['301']])
    media[second] = (200, b'bad')
    execute(manager, 'full', svc)
    assert manager.job['reason'] == 'invalid_response'
    assert manager.notified == ['invalid_response']
    assert run_sync(manager.status(0, 20))['total'] == 0
    assert manager.ledger.baseline('42') == ''
    assert manager.ledger.parts('301') == {1}
    kept = tmp_path / 'media' / '抖音收藏' / '作者' / '301' / '001.webp'
    assert kept.read_bytes() == b'RIFFxxxxWEBP'

    manager, svc, incoming, media = setup(tmp_path, monkeypatch, [['301']])
    execute(manager, 'resume', svc)
    assert incoming == [second, third]
    assert first not in incoming
    assert manager.notified == []
    assert manager.ledger.parts('301') == set()
    assert run_sync(manager.status(0, 20))['total'] == 1
    assert len(list(kept.parent.glob('*.webp'))) == 3


@pytest.mark.parametrize('old_parent', ['', '原昵称'])
def test_resume_old_gallery_moves_only_recorded_parts(tmp_path, monkeypatch, old_parent):
    manager, svc, incoming, _ = setup(tmp_path, monkeypatch, [['301']])
    root = tmp_path / 'media' / '抖音收藏'
    old = root / old_parent / '301'
    old.mkdir(parents=True)
    (old / '001.webp').write_bytes(b'first')
    (old / '099.webp').write_bytes(b'unrelated')
    manager.ledger.add_part('301', 1)
    execute(manager, 'full', svc)
    new = root / '作者' / '301'
    assert (new / '001.webp').read_bytes() == b'first'
    assert (old / '099.webp').exists()
    assert len(incoming) == 2
    assert manager.uploads._next()['folder'] == str(new)
    assert manager.job['downloaded'] == 1


def test_author_symlink_does_not_redirect_download(tmp_path, monkeypatch):
    manager, svc, incoming, _ = setup(tmp_path, monkeypatch, [['201']])
    root = tmp_path / 'media' / '抖音收藏'
    root.mkdir(parents=True)
    (root / '作者').symlink_to(tmp_path, target_is_directory=True)
    execute(manager, 'full', svc)
    assert manager.job['reason'] == 'storage'
    assert not incoming
    assert not (tmp_path / '201').exists()


def test_start_is_rejected_while_running_and_baseline_survives_restart(tmp_path, monkeypatch):
    manager, svc, incoming, media = setup(tmp_path, monkeypatch, [['101']])

    async def busy():
        assert manager.action('full', svc, COOKIE, None)
        assert not manager.action('full', svc, COOKIE, None)
        await manager.task

    run_sync(busy())
    manager.task = None
    assert manager.job['state'] == 'completed'
    assert manager.job['reason'] == ''
    loaded = downloads.CollectionDownloads(str(tmp_path))
    assert loaded.job['state'] == 'completed'
    assert loaded.ledger.baseline('42') == '101'

    async def idle():
        assert not loaded.action('resume', svc, COOKIE, None)
        assert not loaded.action('pause', svc, COOKIE, None)
        assert not loaded.action('pause', svc, COOKIE, None)

    run_sync(idle())


def test_incremental_resume_reads_old_baseline_from_saved_cursor(tmp_path, monkeypatch):
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['101', '102']])
    assert execute(manager, 'full', svc)
    assert manager.ledger.baseline('42') == '101'

    manager, svc, _, _ = setup(
        tmp_path, monkeypatch, [['103', '104']] + [collect.CollectionPausedError('network')] * 4
    )
    execute(manager, 'incremental', svc)
    assert manager.job['state'] == 'paused'
    assert manager.job['reason'] == 'network'
    assert manager.job['cursor'] == '123'
    assert manager.job['pages'] == 1
    assert manager.notified == ['network']

    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['105', '101'], ['106']])
    assert execute(manager, 'resume', svc)
    assert manager.requests == ['123']
    status = run_sync(manager.status(0, 20))
    assert status['state'] == 'completed'
    assert status['downloaded'] == 3
    assert status['skipped'] == 0
    assert {row['id'] for row in status['history']} == {'101', '102', '103', '104', '105'}
    assert manager.ledger.baseline('42') == '103'


def test_fetch_runs_on_caller_loop_while_slot_uses_background_loop(tmp_path, monkeypatch):
    background = asyncio.new_event_loop()
    started = threading.Event()

    def run_background():
        background.call_soon(started.set)
        background.run_forever()

    thread = threading.Thread(target=run_background, daemon=True)
    thread.start()
    assert started.wait(1)
    loops = {}

    class ThreadManager:
        @asynccontextmanager
        async def platform_slot(self, key, priority=False):
            loops['slot'] = asyncio.get_running_loop()
            assert key == 'douyin'
            assert priority is False
            yield

    class ThreadServices:
        settings_config = config(tmp_path)
        recording_manager = ThreadManager()

        @staticmethod
        def run_coro(coro):
            return asyncio.run_coroutine_threadsafe(coro, background)

    @asynccontextmanager
    async def fake_pages(cookie, proxy):
        loops['enter'] = asyncio.get_running_loop()

        async def fetch(cursor):
            loops['fetch'] = asyncio.get_running_loop()
            return '42', [], None

        yield fetch

    monkeypatch.setattr(downloads, 'collection_pages', fake_pages)
    manager = downloads.CollectionDownloads(str(tmp_path))
    manager.pace = lambda seconds: asyncio.sleep(0)
    try:
        assert execute(manager, 'full', ThreadServices())
        assert manager.job['state'] == 'completed'
        assert loops['enter'] is loops['fetch']
        assert loops['slot'] is background
        assert loops['fetch'] is not background
    finally:
        background.call_soon_threadsafe(background.stop)
        thread.join(timeout=2)
        background.close()


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    async def text(self):
        return self.body


class FakeExpectedResponse:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    def value(self):
        async def get():
            return self._response

        return get()


class FakePage:
    def __init__(self, first, evaluated=(200, '{}')):
        self.first = first
        self.evaluated = evaluated
        self.evaluate_cursors = []

    def expect_response(self, predicate, timeout):
        return FakeExpectedResponse(self.first)

    def locator(self, selector):
        return types.SimpleNamespace(first=self)

    async def is_visible(self):
        return False

    async def goto(self, url, **kwargs):
        pass

    async def evaluate(self, script, args):
        self.evaluate_cursors.append(args[1])
        status, body = self.evaluated
        return [status, body]


def patch_async_playwright(monkeypatch, page):
    class FakeBrowser:
        async def new_context(self, **kwargs):
            class Context:
                async def add_cookies(self, cookies):
                    pass

                async def new_page(self):
                    return page

            return Context()

        async def close(self):
            pass

    class FakeDriver:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        class Chromium:
            async def launch(self, **kwargs):
                return FakeBrowser()

        chromium = Chromium()

    fake_api = types.ModuleType('playwright.async_api')
    fake_api.Error = type('FakePlaywrightError', (Exception,), {})
    fake_api.async_playwright = lambda: FakeDriver()
    fake_package = types.ModuleType('playwright')
    fake_package.__path__ = []
    fake_package.async_api = fake_api
    monkeypatch.setitem(sys.modules, 'playwright', fake_package)
    monkeypatch.setitem(sys.modules, 'playwright.async_api', fake_api)


@pytest.mark.parametrize(('first_body', 'reason'), [
    (json.dumps({'status_code': 8}), 'login_required'),
    ('<html>', 'rate_limited'),
])
def test_resume_nonzero_cursor_validates_first_response(monkeypatch, first_body, reason):
    page = FakePage(FakeResponse(200, first_body))
    patch_async_playwright(monkeypatch, page)

    async def go():
        async with collect.collection_pages(COOKIE, None) as fetch:
            return await fetch('123')

    with pytest.raises(collect.CollectionPausedError) as err:
        asyncio.run(go())
    assert str(err.value) == reason
    assert page.evaluate_cursors == []


def test_visible_challenge_without_collection_response_stops_retries(monkeypatch):
    browser_page = FakePage(None)
    patch_async_playwright(monkeypatch, browser_page)

    async def goto(url, **kwargs):
        raise sys.modules['playwright.async_api'].Error('timeout')

    async def challenge():
        return True

    browser_page.goto = goto
    browser_page.is_visible = challenge

    async def go():
        async with collect.collection_pages(COOKIE, None) as fetch:
            await fetch('0')

    with pytest.raises(collect.CollectionPausedError, match='rate_limited'):
        asyncio.run(go())


def test_playwright_failure_can_retry_inside_session(monkeypatch):
    browser_page = FakePage(FakeResponse(200, page(['101'], cursor=0, has_more=0)))
    patch_async_playwright(monkeypatch, browser_page)
    error = sys.modules['playwright.async_api'].Error
    attempts = []

    async def goto(url, **kwargs):
        attempts.append(url)
        if len(attempts) == 1:
            raise error('secret browser message')

    browser_page.goto = goto

    async def go():
        async with collect.collection_pages(COOKIE, None) as fetch:
            with pytest.raises(collect.CollectionPausedError, match='^network$') as err:
                await fetch('0')
            assert err.value.detail == 'FakePlaywrightError'
            return await fetch('0')

    assert asyncio.run(go())[0] == '42'
    assert len(attempts) == 2


def test_resume_nonzero_cursor_uses_saved_cursor_after_first_response(monkeypatch):
    page_response = FakePage(
        FakeResponse(200, page(['101'], cursor=987)),
        (200, page(['102'], cursor=0, has_more=0)),
    )
    patch_async_playwright(monkeypatch, page_response)
    real_sleep = asyncio.sleep

    async def no_sleep(_):
        await real_sleep(0)

    monkeypatch.setattr(collect.asyncio, 'sleep', no_sleep)

    async def go():
        async with collect.collection_pages(COOKIE, None) as fetch:
            return await fetch('123')

    owner, items, cursor = asyncio.run(go())
    assert owner == '42'
    assert [item['aweme_id'] for item in items] == ['102']
    assert cursor is None
    assert page_response.evaluate_cursors == ['123']


@pytest.mark.parametrize(('error', 'reason'), [
    (collect.CollectionPausedError('rate_limited'), 'rate_limited'),
    (collect.CollectionPausedError('login_required'), 'login_required'),
    (collect.CollectionPausedError('invalid_response'), 'invalid_response'),
    (httpx.ConnectError('offline'), 'network'),
])
def test_notify_pause_for_fetch_errors(tmp_path, monkeypatch, error, reason):
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [error] * 4)
    execute(manager, 'full', svc)
    assert manager.delays == ([10, 30, 60] if reason == 'network' else [])
    assert len(manager.requests) == (4 if reason == 'network' else 1)
    assert manager.job['state'] == 'paused'
    assert manager.job['reason'] == reason
    assert manager.notified == [reason]


def test_storage_error_pauses_and_notifies(tmp_path, monkeypatch):
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [['101']])

    def broken_save(job, record=None):
        raise OSError('disk full')

    manager.ledger.save = broken_save
    execute(manager, 'full', svc)
    assert manager.job['state'] == 'paused'
    assert manager.job['reason'] == 'storage'
    assert manager.notified == ['storage']


def test_consecutive_failure_pause_keeps_retry_checkpoint_and_successes(tmp_path, monkeypatch):
    missing = {'102', '103', '104'}

    def handler(request):
        item_id = request.url.path.strip('/').split('.')[0]
        if item_id in missing:
            return httpx.Response(404)
        body = b'\x00\x00\x00\x20ftypisom-video'
        return httpx.Response(200, content=body, headers={'content-length': str(len(body))})

    manager, svc, _, _ = setup(
        tmp_path, monkeypatch,
        [['101', '102', '103', '104'], ['101', '102', '103', '104']],
        handler=handler,
    )

    execute(manager, 'full', svc)
    assert manager.job['state'] == 'paused'
    assert manager.job['reason'] == 'invalid_response'
    assert manager.job['cursor'] == '0'
    assert manager.job['pages'] == 0
    assert manager.job['seen'] == ['101', '102', '103']
    assert manager.notified == ['invalid_response']
    status = run_sync(manager.status(0, 20))
    assert [row['id'] for row in status['history']] == ['101']
    assert status['downloaded'] == 1
    assert status['failed'] == 3

    missing.clear()
    manager.task = None
    manager.notified.clear()
    assert execute(manager, 'resume', svc)
    status = run_sync(manager.status(0, 20))
    assert status['state'] == 'completed'
    assert {row['id'] for row in status['history']} == {'101', '104'}
    assert manager.job['seen'] == ['101', '102', '103', '104']


def test_generic_error_logs_type_only_without_credentials(tmp_path, monkeypatch):
    logs = []

    class FakeLogger:
        def error(self, message, **kwargs):
            logs.append((message, kwargs))

        def warning(self, message, **kwargs):
            logs.append((message, kwargs))

        def opt(self, **kwargs):
            logs.append(('opt', kwargs))
            return self

    monkeypatch.setattr(downloads, 'logger', FakeLogger())
    secret = 'sessionid=secret-token'
    manager, svc, _, _ = setup(tmp_path, monkeypatch, [RuntimeError(f'unexpected {secret}')])
    execute(manager, 'full', svc)
    assert manager.job['state'] == 'paused'
    assert manager.job['reason'] == 'invalid_response'
    assert manager.notified == ['invalid_response']
    assert len(logs) == 1
    message, kwargs = logs[0]
    assert 'RuntimeError' in message
    assert secret not in message
    assert not kwargs.get('exception')
