"""Serial Douyin collection downloads. The ledger lives on the config volume, separate from media."""

import asyncio
import json
import sqlite3
import time
from contextlib import closing, suppress
from pathlib import Path

import aiofiles
import httpx

from ..messages.notification_service import NotificationService
from ..utils.logger import logger
from .collection_uploads import SCHEMA, CollectionUploads, author_folder, manifest_for
from .platforms.douyin_collections import CollectionPausedError, check_status, collection_pages, media_urls
from .platforms.douyin_login import REAL_UA
from .platforms.room_validity import resolve_platform_proxy

RETRY_DELAYS = (10, 30, 60)


def ids_of(items):
    return [str(item.get('aweme_id') or '') for item in items]


def new_job(mode):
    return {'state': 'running', 'mode': mode, 'reason': '', 'pages': 0, 'scanned': 0, 'downloaded': 0,
            'skipped': 0, 'failed': 0, 'current': '', 'part': 0, 'parts': 0, 'bytes': 0, 'size': 0,
            'cursor': '0', 'seen': [], 'owner': '', 'head': ''}


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def load(self):
        with closing(self.connect()) as db:
            db.executescript(SCHEMA + '''
                CREATE TABLE IF NOT EXISTS job (id INTEGER PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS baseline (owner TEXT PRIMARY KEY, head TEXT);
                CREATE TABLE IF NOT EXISTS collection_schedule (id INTEGER PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS parts (id TEXT, part INTEGER, PRIMARY KEY(id, part));
                CREATE TABLE IF NOT EXISTS history (id TEXT PRIMARY KEY, title TEXT, author TEXT,
                    kind TEXT, files INTEGER, completed_at INTEGER);
            ''')
            row = db.execute('SELECT data FROM job WHERE id=1').fetchone()
            if not row:
                return dict(new_job('full'), state='idle')
            job = json.loads(row[0])
            if job['state'] in ('running', 'pausing'):
                job.update(state='paused', reason='interrupted')
            return job

    def save(self, job, record=None):
        with closing(self.connect()) as db, db:
            if record:
                entry, paths = record
                manifest = manifest_for(paths)
                db.execute('INSERT INTO history VALUES (?,?,?,?,?,?)', entry)
                db.execute('INSERT INTO collection_uploads(id,folder,manifest) VALUES (?,?,?)',
                           (entry[0], str(paths[0].parent.absolute()), json.dumps(manifest)))
                db.execute('DELETE FROM parts WHERE id=?', (entry[0],))
            if job['state'] == 'completed' and not job['failed'] and job['head']:
                db.execute('INSERT OR REPLACE INTO baseline VALUES (?,?)', (job['owner'], job['head']))
            db.execute('INSERT OR REPLACE INTO job VALUES (1,?)', (json.dumps(job),))

    def load_schedule(self):
        with closing(self.connect()) as db:
            row = db.execute('SELECT data FROM collection_schedule WHERE id=1').fetchone()
            return json.loads(row[0]) if row else {'enabled': False, 'interval_minutes': 60, 'configured_at': 0}

    def save_schedule(self, schedule):
        with closing(self.connect()) as db, db:
            db.execute('INSERT OR REPLACE INTO collection_schedule VALUES (1,?)', (json.dumps(schedule),))

    def baseline(self, owner):
        with closing(self.connect()) as db:
            row = db.execute('SELECT head FROM baseline WHERE owner=?', (owner,)).fetchone()
            return row[0] if row else ''

    def completed(self, ids):
        with closing(self.connect()) as db:
            marks = ','.join('?' for _ in ids)
            known = db.execute(f'SELECT id FROM history WHERE id IN ({marks})', ids)
            return {r[0] for r in known}

    def parts(self, id):
        with closing(self.connect()) as db:
            return {r[0] for r in db.execute('SELECT part FROM parts WHERE id=?', (id,))}

    def add_part(self, id, part):
        with closing(self.connect()) as db, db:
            db.execute('INSERT OR IGNORE INTO parts VALUES (?,?)', (id, part))

    def history(self, offset, limit):
        with closing(self.connect()) as db:
            total = db.execute('SELECT count(*) FROM history').fetchone()[0]
            rows = db.execute('''SELECT h.*, CASE u.uploaded WHEN 1 THEN 'uploaded' WHEN 0 THEN 'pending'
                                 ELSE 'local' END AS upload_status FROM history h
                                 LEFT JOIN collection_uploads u ON u.id=h.id
                                 ORDER BY h.rowid DESC LIMIT ? OFFSET ?''', (limit, offset))
            return {'total': total, 'history': [dict(r) for r in rows]}


IMAGE_SUFFIXES = ('.jpg', '.png', '.webp', '.gif', '.avif', '.heic')


def work_folder(root, author, ident, done):
    folder = root / author_folder(author) / ident
    if root.is_symlink() or folder.parent.is_symlink() or folder.is_symlink():
        raise OSError('Unsafe collection folder')
    # Only look for old layouts on a partial gallery, never during a normal full scan.
    if done:
        stems = {f'{index:03}' for index in done}
        for source in [root / ident, *root.glob(f'*/{ident}')]:
            if source == folder or source.is_symlink() or source.parent.is_symlink():
                continue
            for path in source.glob('*'):
                if (path.suffix not in IMAGE_SUFFIXES or path.stem not in stems
                        or path.is_symlink() or not path.is_file()):
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                if not (folder / path.name).exists():
                    path.rename(folder / path.name)
    return folder


def extension(chunk, images):
    try:
        if not images and chunk[4:8] == b'ftyp' and chunk[8:12] not in (b'heic', b'mif1', b'avif'):
            return '.mp4'
        if images:
            if chunk.startswith(b'\xff\xd8\xff'):
                return '.jpg'
            if chunk.startswith(b'\x89PNG\r\n\x1a\n'):
                return '.png'
            if chunk[8:12] == b'WEBP':
                return '.webp'
            if chunk[4:12] in (b'ftypavif', b'ftypheic'):
                return '.' + chunk[8:12].decode()
            if chunk.startswith(b'GIF8'):
                return '.gif'
    except (IndexError, UnicodeDecodeError):
        pass
    raise ValueError('Unknown media format')


class CollectionDownloads:
    def __init__(self, run_path, settings=None):
        self.settings = settings
        self.ledger = Ledger(Path(run_path) / 'config' / 'douyin_collections.sqlite3')
        self.job = self.ledger.load()
        self.uploads = CollectionUploads(self.ledger, self.notify_pause)
        self.task = None
        self.stop = asyncio.Event()
        self.last_request = 0
        self.schedule = self.ledger.load_schedule()
        self._schedule_lock = asyncio.Lock()
        self._services = None
        self._timer = None

    def start_schedule(self, services):
        self._services = services
        self._arm_timer()

    async def set_schedule(self, enabled, interval_minutes):
        async with self._schedule_lock:
            schedule = {'enabled': enabled, 'interval_minutes': interval_minutes, 'configured_at': int(time.time())}
            try:
                await asyncio.to_thread(self.ledger.save_schedule, schedule)
                self.schedule = schedule
            finally:
                self._arm_timer()

    def next_at(self):
        if not self.schedule['enabled'] or self.job['state'] in ('running', 'pausing'):
            return 0
        # Only retry a network pause from an automatic run. Never replace a user's checkpoint.
        if self.job['state'] == 'paused' and not (self.job.get('automatic') and self.job['reason'] == 'network'):
            return 0
        since = max(self.schedule['configured_at'], self.job.get('finished_at', 0))
        return since + self.schedule['interval_minutes'] * 60

    def _arm_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None
        due = self.next_at()
        if self._services and due and not (self.task and not self.task.done()):
            self._timer = asyncio.get_running_loop().call_later(max(0, due - time.time()), self._auto_start)

    def _auto_start(self):
        self._timer = None
        services = self._services
        if not services or not self.next_at() or self._schedule_lock.locked():
            return
        settings = services.settings_config
        cookie = (settings.get_cookies_value('douyin') or '').strip()
        proxy = resolve_platform_proxy(settings.user_config, 'douyin')
        action = 'resume' if self.job['state'] == 'paused' else 'incremental'
        self.action(action, services, cookie, proxy, automatic=True)

    async def notify_pause(self, reason, upload=False, live=False):
        config = self.settings.user_config if self.settings else {}
        api = config.get('bark_webhook_url')
        if not config.get('bark_enabled') or not api:
            return
        reasons = {'transfer': '上传失败', 'verification': '远端回读校验失败', 'local': '源文件缺失或已变化',
                   'unavailable': 'rclone 或配置不可用', 'storage': '存储异常', 'network': '网络异常',
                   'rate_limited': '抖音限制访问', 'login_required': '抖音登录失效',
                   'invalid_response': '收藏数据异常或连续下载失败'}
        title = 'StreamCap · 收藏上传 115 已暂停' if upload else 'StreamCap · 抖音收藏下载已暂停'
        if live:
            title = 'StreamCap · 抖音直播上传 115 已暂停'
        page = '视频管理页' if live else '收藏下载页'
        try:
            await NotificationService().send_to_bark(
                api=api, title=title, content=f"{reasons.get(reason, '任务异常')}，请检查后在{page}继续。",
                level=config.get('bark_interrupt_level', 'active'), sound=config.get('bark_sound', ''),
                group='StreamCap', auto_copy=0,
            )
        except Exception as exc:
            logger.warning(f'Collection pause notification failed: {type(exc).__name__}')

    async def status(self, offset, limit):
        history = await asyncio.to_thread(self.ledger.history, offset, limit)
        upload = await self.uploads.status(history['history'])
        private = ('owner', 'head', 'seen', 'cursor', 'failure_streak', 'finished_at', 'automatic')
        schedule = {'enabled': self.schedule['enabled'], 'interval_minutes': self.schedule['interval_minutes'],
                    'next_at': self.next_at()}
        return {**{k: v for k, v in self.job.items() if k not in private}, **history, 'upload': upload,
                'schedule': schedule}

    def action(self, action, services, cookie, proxy, *, automatic=False):
        if self.task and not self.task.done():
            if action != 'pause' or self.job['state'] != 'running':
                return False
            self.job['state'] = 'pausing'
            self.stop.set()
            return True
        if action == 'pause':
            return False
        if action == 'resume' and self.job['state'] != 'paused':
            return False
        if action != 'resume':
            self.job = new_job(action)
        self.job.update(state='running', reason='', current='', bytes=0, size=0, part=0, parts=0, automatic=automatic)
        self.stop.clear()
        self.task = asyncio.create_task(self.run(services, cookie, proxy))
        self._arm_timer()
        self.task.add_done_callback(lambda _: self._arm_timer())
        return True

    async def shutdown(self):
        self._services = None
        self._arm_timer()
        await self.uploads.shutdown()
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _wait(self, delay):
        if delay > 0 and not self.stop.is_set():
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.stop.wait(), delay)
        if self.stop.is_set():
            raise CollectionPausedError('manual')

    async def pace(self, seconds):
        await self._wait(self.last_request + seconds - time.monotonic())
        self.last_request = time.monotonic()

    async def _retry_network(self, stage, operation, *args):
        for attempt, delay in enumerate((*RETRY_DELAYS, 0), 1):
            try:
                return await operation(*args)
            except CollectionPausedError as exc:
                if str(exc) != 'network':
                    raise
                detail = exc.detail or 'network'
            except httpx.HTTPError as exc:
                detail = type(exc).__name__
            job = self.job
            logger.warning(
                f'Collection {stage} page={job["pages"] + 1} item={job["scanned"] + 1} '
                f'part={job["part"]}/{job["parts"]} bytes={job["bytes"]}/{job["size"]} '
                f'attempt={attempt} error={detail} retry_in={delay}s'
            )
            if not delay:
                raise CollectionPausedError('network')
            await self._wait(delay)

    async def run(self, services, cookie, proxy):
        job = self.job
        headers = {'User-Agent': REAL_UA, 'Referer': 'https://www.douyin.com/'}
        reason = 'interrupted'
        stop_at = ''
        baseline_loaded = False
        try:
            root = Path(services.settings_config.get_video_save_path()) / '抖音收藏'
            await asyncio.to_thread(self.ledger.save, dict(job))
            async with collection_pages(cookie, proxy) as fetch, httpx.AsyncClient(
                headers=headers, timeout=45, follow_redirects=True, proxy=proxy or None
            ) as client:
                async def reserve_slot():
                    async with services.recording_manager.platform_slot('douyin', priority=False):
                        return None

                async def fetch_page():
                    await self.pace(5)
                    future = services.run_coro(reserve_slot())
                    if future is None:
                        raise CollectionPausedError('unavailable')
                    if isinstance(future, asyncio.Future):
                        await future
                    else:
                        await asyncio.wrap_future(future)
                    if self.stop.is_set():
                        raise CollectionPausedError('manual')
                    return await fetch(job['cursor'])

                while True:
                    owner, items, cursor = await self._retry_network('list', fetch_page)
                    if job['owner'] and job['owner'] != owner:
                        raise CollectionPausedError('account_changed')
                    job['owner'] = owner
                    if job['mode'] == 'incremental' and not baseline_loaded:
                        baseline_loaded = True
                        stop_at = await asyncio.to_thread(self.ledger.baseline, owner)
                        if not stop_at:
                            job['mode'] = 'full'
                    first_page = job['pages'] == 0 and job['cursor'] == '0'
                    if first_page and items:
                        job['head'] = ids_of(items)[0]
                    if await self.process_page(client, root, items, stop_at) or cursor is None:
                        break
                    job.update(cursor=cursor, seen=[], pages=job['pages'] + 1)
                    await asyncio.to_thread(self.ledger.save, dict(job))
            if self.stop.is_set():
                raise CollectionPausedError('manual')
            job.update(state='completed', pages=job['pages'] + 1, current='', reason='')
            reason = ''
        except CollectionPausedError as exc:
            reason = str(exc)
        except (OSError, sqlite3.Error) as exc:
            logger.warning(f'Collection storage error: {type(exc).__name__}')
            reason = 'storage'
        except Exception as exc:
            logger.error(f'Collection sync stopped: {type(exc).__name__}')
            reason = 'invalid_response'
        finally:
            job['finished_at'] = int(time.time())
            if self.stop.is_set() and reason == 'network':
                reason = 'manual'
            if reason:
                job.update(state='paused', reason=reason)
            try:
                await asyncio.to_thread(self.ledger.save, dict(job))
            except (OSError, sqlite3.Error):
                job.update(state='paused', reason='storage')
                reason = 'storage'
            if reason in ('rate_limited', 'network', 'login_required', 'invalid_response', 'storage'):
                if not self.next_at():
                    await self.notify_pause(reason)

    async def process_page(self, client, root, items, stop_at=''):
        job = self.job
        ids = ids_of(items)
        if any(not id.isdecimal() or len(id) > 30 for id in ids):
            raise CollectionPausedError('invalid_response')
        known = await asyncio.to_thread(self.ledger.completed, ids)
        for id, item in zip(ids, items):
            if self.stop.is_set():
                raise CollectionPausedError('manual')
            if stop_at and id == stop_at:
                return True
            if id in job['seen']:
                continue
            record = None
            if id in known:
                result = 'skipped'
            else:
                record = await self.download_item(client, root, id, item)
                result = 'downloaded' if record else 'failed'
            job['failure_streak'] = job.get('failure_streak', 0) + 1 if result == 'failed' else 0
            if job['failure_streak'] >= 3:
                job['failure_streak'] = 0
                job['failed'] += 1
                job['scanned'] += 1
                raise CollectionPausedError('invalid_response')
            updated = dict(job, seen=[*job['seen'], id], current='', size=0, bytes=0, part=0, parts=0,
                           scanned=job['scanned'] + 1)
            updated[result] += 1
            await asyncio.to_thread(self.ledger.save, updated, record)
            job.update(updated)
            if record:
                self.uploads.wake.set()
        return False

    async def download_item(self, client, root, id, item):
        urls = media_urls(item)
        if not urls:
            return None
        title = str(item.get('desc') or '')[:300]
        author = str((item.get('author') or {}).get('nickname') or '')[:100]
        images = bool(item.get('images'))
        done = await asyncio.to_thread(self.ledger.parts, id)
        folder = await asyncio.to_thread(work_folder, root, author, id, done)
        paths = []
        for index, url in enumerate(urls, 1):
            if index in done:
                existing = await asyncio.to_thread(lambda i=index: list(folder.glob(f'{i:03}.*')))
                if len(existing) == 1 and existing[0].suffix in IMAGE_SUFFIXES and not existing[0].is_symlink():
                    paths.append(existing[0])
                    continue
            await self.pace(3)
            self.job.update(current=title or id, part=index, parts=len(urls), bytes=0, size=0)
            dest = folder / (f'{index:03}' if images else id)
            saved = await self._retry_network('media', self.download_file, client, url, dest, images)
            if not saved:
                return None
            paths.append(saved)
            if index < len(urls):
                await asyncio.to_thread(self.ledger.add_part, id, index)
        return (id, title, author, 'images' if images else 'video', len(urls), int(time.time())), paths

    async def download_file(self, client, url, dest, images):
        self.job.update(bytes=0, size=0)
        async with client.stream('GET', url) as response:
            if response.status_code in (404, 410):
                return False
            check_status(response.status_code)
            size = int(response.headers.get('content-length') or 0)
            self.job['size'] = size
            await asyncio.to_thread(dest.parent.mkdir, parents=True, exist_ok=True)
            temp = dest.with_suffix('.part')
            try:
                suffix = None
                header = b''
                await asyncio.to_thread(temp.unlink, missing_ok=True)
                async with aiofiles.open(temp, 'xb') as out:
                    async for chunk in response.aiter_bytes(256 * 1024):
                        if self.stop.is_set():
                            raise CollectionPausedError('manual')
                        if suffix is None:
                            header += chunk
                            if len(header) >= 12:
                                suffix = extension(header, images)
                        await out.write(chunk)
                        self.job['bytes'] += len(chunk)
                if not self.job['bytes'] or (size and self.job['bytes'] != size):
                    raise CollectionPausedError('network', 'incomplete_body')
                if suffix is None:
                    raise ValueError('Incomplete media header')
                return await asyncio.to_thread(temp.replace, dest.with_suffix(suffix))
            finally:
                await asyncio.to_thread(temp.unlink, missing_ok=True)
