"""Shared 115 transfer worker and the automatic collection archive."""

import asyncio
import hashlib
import json
import re
import shutil
import sqlite3
import time
from contextlib import closing, suppress
from pathlib import Path

from ..utils.logger import logger
from ..utils.utils import clean_name
from .webdav_storage import StorageError, public_config, rclone_env, read_config

RETRY_DELAYS = (60, 300)
SCHEMA = '''
    CREATE TABLE IF NOT EXISTS collection_uploads (
        id TEXT PRIMARY KEY, folder TEXT NOT NULL, manifest TEXT NOT NULL,
        verified INTEGER DEFAULT 0, uploaded INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS upload_pending ON collection_uploads(uploaded);
    CREATE TABLE IF NOT EXISTS upload_control (
        id INTEGER PRIMARY KEY, state TEXT, reason TEXT, attempts INTEGER, retry_at INTEGER
    );
    INSERT OR IGNORE INTO upload_control VALUES (1, 'disabled', '', 0, 0);
'''


class ArchiveError(Exception):
    pass


def author_folder(author):
    # Leave room for four-byte characters and keep numeric names distinct from legacy work IDs.
    name = clean_name(re.sub(r'[\x00-\x1f\x7f]', '_', author or ''), '未知博主', remove_emoji=False)[:60]
    if name.isdecimal() or name.upper() in ('CON', 'PRN', 'AUX', 'NUL') or re.fullmatch(r'(?i)(com|lpt)\d', name):
        return f'博主_{name}'
    return name


def file_digest(path):
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            sha.update(block)
    return sha.hexdigest()


def manifest_for(paths):
    return [(p.name, p.stat().st_size, file_digest(p)) for p in paths]


def check_local(path, size, digest):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size or file_digest(path) != digest:
        raise ArchiveError('local')


class RcloneQueue:
    control_id: int
    table: str
    source: str
    title_column: str
    manual = False
    dir_key = 'collection_dir'

    def __init__(self, ledger, notify):
        self.ledger = ledger
        self.config = ledger.path.parent / 'rclone-115.conf'
        try:
            self.storage = public_config(read_config(self.config))
        except (OSError, StorageError):
            self.storage = {}
        self.notify = notify
        self.wake = asyncio.Event()
        self.lock = asyncio.Lock()
        self.task = None
        self.current = None
        self.stage = ''
        self.size = self.bytes = 0
        with closing(ledger.connect()) as db:
            self.control = dict(db.execute('SELECT state,reason,attempts,retry_at FROM upload_control WHERE id=?',
                                           (self.control_id,)).fetchone())

    def ready(self):
        return bool(self.storage and self.config.is_file() and shutil.which('rclone'))

    def start(self):
        if self.control['state'] == 'idle' and (not self.task or self.task.done()):
            self.task = asyncio.create_task(self.run())

    async def shutdown(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def _save(self, control, completed=None):
        with closing(self.ledger.connect()) as db, db:
            db.execute('''UPDATE upload_control SET state=:state,reason=:reason,
                          attempts=:attempts,retry_at=:retry_at WHERE id=:id''', dict(control, id=self.control_id))
            if completed:
                db.execute(f'UPDATE {self.table} SET uploaded=1 WHERE id=?', (completed,))

    async def action(self, action):
        async with self.lock:
            state = self.control['state']
            if action == 'pause' and state == 'idle':
                update = dict(self.control, state='paused', reason='manual', retry_at=0)
            elif (action, state) in (('enable', 'disabled'), ('resume', 'paused')) and self.ready():
                update = {'state': 'idle', 'reason': '', 'attempts': 0, 'retry_at': 0}
            else:
                return False
            await asyncio.to_thread(self._save, update)
            self.control = update
            self.wake.set()
            self.start()
            return True

    def _summary(self):
        with closing(self.ledger.connect()) as db:
            counts = dict(db.execute(f'SELECT uploaded, count(*) FROM {self.table} GROUP BY uploaded'))
            rows = db.execute(f'''SELECT u.id, {self.title_column} AS title FROM {self.source}
                                  WHERE u.uploaded=0 ORDER BY u.rowid LIMIT 10''')
            return {'pending': counts.get(0, 0), 'uploaded': counts.get(1, 0), 'queue': [dict(r) for r in rows]}

    async def status(self, history=()):
        summary = await asyncio.to_thread(self._summary)
        state = self.control['state']
        if self.current:
            state = 'uploading'
        elif state == 'idle' and self.control['retry_at']:
            state = 'retrying'
        head = summary['queue'][0]['id'] if summary['queue'] else None
        for row in history:
            if row['upload_status'] != 'pending':
                continue
            if self.current and self.current['id'] == row['id']:
                row['upload_status'] = 'uploading'
            elif self.control['attempts'] and row['id'] == head:
                row['upload_status'] = 'failed'
            elif state == 'disabled':
                row['upload_status'] = 'local'
        return {**summary, **self.control, 'state': state, 'ready': self.ready(), 'stage': self.stage,
                'current': (self.current['title'] or self.current['id']) if self.current else '',
                'bytes': self.bytes, 'size': self.size, 'remote_dir': self.storage.get(self.dir_key, ''),
                'verify': self.storage.get('verify', True), 'delete_local': self.storage.get('delete_local', False)}

    def _next(self):
        with closing(self.ledger.connect()) as db:
            return db.execute(f'''SELECT *, {self.title_column} AS title FROM {self.source}
                                  WHERE u.uploaded=0 ORDER BY u.rowid LIMIT 1''').fetchone()

    async def run(self):
        try:
            while self.control['state'] == 'idle':
                self.wake.clear()
                delay = self.control['retry_at'] - time.time()
                if delay > 0:
                    with suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self.wake.wait(), delay)
                    continue
                row = await asyncio.to_thread(self._next)
                if not row:
                    if self.manual:
                        return
                    await self.wake.wait()
                    continue
                # Settings writes take both queue locks; never switch targets mid-transfer.
                async with self.lock:
                    if self.control['state'] != 'idle':
                        return
                    self.current = row
                reason = ''
                try:
                    if not self.ready():
                        raise ArchiveError('unavailable')
                    await self.archive(row)
                except ArchiveError as exc:
                    reason = str(exc)
                except (OSError, sqlite3.Error, ValueError):
                    reason = 'storage'
                finally:
                    self.current = None
                    self.stage = ''
                    self.bytes = self.size = 0
                async with self.lock:
                    update = dict(self.control, retry_at=0, attempts=0)
                    if reason and update['state'] == 'idle':
                        attempts = self.control['attempts'] + 1
                        update.update(reason=reason, attempts=attempts)
                        if attempts > len(RETRY_DELAYS) or reason == 'unavailable':
                            update['state'] = 'paused'
                        else:
                            update['retry_at'] = int(time.time()) + RETRY_DELAYS[attempts - 1]
                    elif update['state'] == 'idle':
                        update['reason'] = ''
                    await asyncio.to_thread(self._save, update, None if reason else row['id'])
                    self.control = update
                if reason and update['state'] == 'paused' and update['reason'] != 'manual':
                    await self.notify(reason, upload=True)
        except Exception as exc:
            logger.error(f'115 archive worker stopped: {type(exc).__name__}')
            self.control.update(state='paused', reason='storage', retry_at=0)
            with suppress(sqlite3.Error):
                await asyncio.to_thread(self._save, self.control)
            await self.notify('storage', upload=True)

    async def copy_verified(self, path, remote, size, digest):
        self.stage, self.size, self.bytes = 'uploading', size, 0
        await self.rclone('copyto', str(path), remote, '--ignore-existing',
                          '--use-json-log', '--stats=1s', '--stats-log-level=NOTICE')
        self.stage, self.bytes = 'verifying', 0
        if self.storage['verify']:
            await self.rclone('cat', remote, digest=digest)
        else:
            # copyto --immutable can still overwrite a differently sized WebDAV file.
            stat = await self.rclone('lsjson', '--stat', remote)
            if not isinstance(stat, dict) or stat.get('Size') != size:
                raise ArchiveError('verification')

    async def rclone(self, *args, digest=None):
        stat = args[0] == 'lsjson'
        proc = await asyncio.create_subprocess_exec(
            'rclone', '--config', str(self.config), '--retries=1', '--low-level-retries=1',
            '--contimeout=15s', '--timeout=90s', *args, env=rclone_env(),
            stdout=asyncio.subprocess.PIPE if digest or stat else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL if digest or stat else asyncio.subprocess.PIPE,
        )
        try:
            if stat:
                output, _ = await proc.communicate()
                if proc.returncode:
                    raise ArchiveError('verification')
                try:
                    return json.loads(output)
                except ValueError:
                    raise ArchiveError('verification') from None
            if digest:
                sha = hashlib.sha256()
                while chunk := await proc.stdout.read(256 * 1024):
                    sha.update(chunk)
                    self.bytes += len(chunk)
            else:
                async for line in proc.stderr:
                    with suppress(ValueError, KeyError):
                        self.bytes = json.loads(line)['stats']['bytes']
            if await proc.wait():
                raise ArchiveError('verification' if digest else 'transfer')
            if digest and (self.bytes != self.size or sha.hexdigest() != digest):
                raise ArchiveError('verification')
        finally:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.communicate()


class CollectionUploads(RcloneQueue):
    control_id = 1
    table = 'collection_uploads'
    source = 'collection_uploads u JOIN history h ON h.id=u.id'
    title_column = 'h.title'

    def _verified(self, item_id):
        with closing(self.ledger.connect()) as db, db:
            db.execute('UPDATE collection_uploads SET verified=1 WHERE id=?', (item_id,))

    async def archive(self, row):
        folder = Path(row['folder'])
        files = json.loads(row['manifest'])
        remote = f"115:{self.storage[self.dir_key]}/{author_folder(row['author'])}/{row['id']}"
        if (folder.is_symlink() or folder.parent.is_symlink() or folder.name != row['id']
                or not row['id'].isdecimal() or not files):
            raise ArchiveError('local')
        for name, size, digest in files:
            if Path(name).name != name or not size:
                raise ArchiveError('local')
            path = folder / name
            if not row['verified']:
                await asyncio.to_thread(check_local, path, size, digest)
                await self.copy_verified(path, f'{remote}/{name}', size, digest)
        # Persist the receipt before unlinking. A restart during cleanup must not require the missing sources.
        if not self.storage['verify']:
            return
        if not row['verified']:
            await asyncio.to_thread(self._verified, row['id'])
        if not self.storage['delete_local']:
            return
        self.stage = 'cleanup'
        await asyncio.to_thread(self._cleanup, folder, files)

    @staticmethod
    def _cleanup(folder, files):
        for name, size, digest in files:
            path = folder / name
            if path.exists():
                check_local(path, size, digest)
                path.unlink()
        with suppress(OSError):
            folder.rmdir()  # Leave unrelated files alone.
