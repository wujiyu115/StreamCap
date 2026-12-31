"""One manual snapshot of 抖音直播 per click. No watcher and no automatic rescan."""

import asyncio
import os
import sqlite3
import time
from contextlib import closing
from functools import partial
from pathlib import Path

from ..utils.logger import logger
from .collection_uploads import ArchiveError, RcloneQueue, check_local, file_digest
from .pose import file_watch

SCHEMA = '''
    CREATE TABLE IF NOT EXISTS live_uploads (
        id TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime INTEGER NOT NULL, inode INTEGER NOT NULL,
        digest TEXT, uploaded INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS live_pending ON live_uploads(uploaded);
    CREATE TABLE IF NOT EXISTS live_batch (id INTEGER PRIMARY KEY, root TEXT, skipped INTEGER);
    INSERT OR IGNORE INTO live_batch VALUES (1, '', 0);
    INSERT OR IGNORE INTO upload_control VALUES (2, 'idle', '', 0, 0);
'''


class LiveUploads(RcloneQueue):
    manual = True
    dir_key = 'live_dir'
    control_id = 2
    table = 'live_uploads'
    source = 'live_uploads u'
    title_column = 'u.id'

    def __init__(self, services):
        self.services = services
        ledger = services.collections.ledger
        with closing(ledger.connect()) as db:
            db.executescript(SCHEMA)
            self.root, self.skipped = db.execute('SELECT root, skipped FROM live_batch').fetchone()
        super().__init__(ledger, partial(services.collections.notify_pause, live=True))
        self.scanning = False
        if self.control['state'] == 'idle' and self._next():
            self.control.update(state='paused', reason='interrupted', retry_at=0)
            self._save(self.control)

    async def status(self):
        status = await super().status()
        if self.scanning:
            status.update(state='scanning', reason='')
        status['skipped'] = self.skipped
        return status

    async def action(self, action):
        if self.scanning:
            return False
        if action != 'start':
            if action == 'pause' and (not self.task or self.task.done()):
                return False
            return await super().action(action)
        async with self.lock:
            if not self.ready() or (self.task and not self.task.done()):
                return False
            self.scanning = True
            self.task = asyncio.create_task(self._start_batch())
            return True

    async def _start_batch(self):
        try:
            root = Path(self.services.settings_config.get_video_save_path()).absolute() / '抖音直播'
            files, skipped = await asyncio.to_thread(self._scan, root)
            await asyncio.to_thread(self._replace_batch, str(root), files, skipped)
            self.root, self.skipped = str(root), skipped
            self.control.update(state='idle', attempts=0, retry_at=0, reason='')
        except (OSError, ValueError, sqlite3.Error) as exc:
            logger.warning(f'115 live scan stopped: {type(exc).__name__}')
            self.control.update(state='paused', reason='storage', retry_at=0)
            await self.notify('storage', upload=True)
            return
        finally:
            self.scanning = False
        await self.run()

    def _replace_batch(self, root, files, skipped):
        with closing(self.ledger.connect()) as db, db:
            db.execute('DELETE FROM live_uploads')
            db.executemany('INSERT INTO live_uploads(id,size,mtime,inode) VALUES (?,?,?,?)', files)
            db.execute('UPDATE live_batch SET root=?, skipped=?', (root, skipped))
            db.execute("UPDATE upload_control SET state='idle',reason='',attempts=0,retry_at=0 WHERE id=2")

    def _busy(self):
        busy = self.services.pose_task_manager.active_files() | self.services.upload_manager.active_files()
        prefixes = []
        for recording in list(self.services.recording_manager.recordings):
            path = getattr(recording, 'current_output_file', None)
            if recording.is_recording and path:
                # Closed segments are still needed when pose detection is submitted at end of stream.
                path = os.path.abspath(path)
                if '_%03d.' in path:
                    prefixes.append(path.rsplit('%03d.', 1)[0])
                else:
                    busy.add(path)
        return busy, tuple(prefixes)

    def _scan(self, root):
        if root.is_symlink() or not root.parent.is_dir():
            raise NotADirectoryError(root)
        if not root.exists():
            return [], 0
        busy, prefixes = self._busy()
        cutoff = time.time() - 60
        candidates = {}
        skipped = 0

        def scan_error(exc):
            raise exc

        for directory, subdirs, names in os.walk(root, onerror=scan_error):
            subdirs[:] = sorted(d for d in subdirs if not d.startswith('.'))
            for name in sorted(names):
                path = Path(directory, name)
                if (name.startswith('.') or name.lower().endswith(('.tmp', '.part', '.faststart.mp4', '.partial'))
                        or path.is_symlink() or not path.is_file()
                        or str(path) in busy or str(path).startswith(prefixes)):
                    skipped += 1
                    continue
                info = path.stat()
                if not info.st_size or info.st_mtime > cutoff:
                    skipped += 1
                    continue
                candidates[str(path)] = (path.relative_to(root).as_posix(), info.st_size, info.st_mtime_ns, info.st_ino)
        ready, occupied = file_watch.filter_ready(list(candidates))
        return [candidates[path] for path in ready], skipped + len(occupied)

    def _check(self, row, path):
        root = Path(self.services.settings_config.get_video_save_path()).absolute() / '抖音直播'
        busy, prefixes = self._busy()
        if (str(root) != self.root or not path.is_relative_to(root) or path.resolve() != path
                or not path.is_file() or str(path) in busy or str(path).startswith(prefixes)
                or file_watch._has_open_handle(str(path))):
            raise ArchiveError('local')
        info = path.stat()
        if (info.st_size, info.st_mtime_ns, info.st_ino) != (row['size'], row['mtime'], row['inode']):
            raise ArchiveError('local')

    def _receipt(self, item_id, digest):
        with closing(self.ledger.connect()) as db, db:
            db.execute('UPDATE live_uploads SET digest=? WHERE id=?', (digest, item_id))

    async def archive(self, row):
        path = Path(self.root, row['id'])
        digest = row['digest']
        if digest and not await asyncio.to_thread(path.exists):
            return  # Interrupted after unlink, before marking the row complete.
        await asyncio.to_thread(self._check, row, path)
        self.size = row['size']
        if not digest:
            digest = await asyncio.to_thread(file_digest, path)
            remote = f"115:{self.storage[self.dir_key]}/{row['id']}"
            await self.copy_verified(path, remote, row['size'], digest)
            if self.storage['delete_local']:
                await asyncio.to_thread(self._receipt, row['id'], digest)
        if not self.storage['delete_local']:
            return
        self.stage = 'cleanup'
        await asyncio.to_thread(check_local, path, row['size'], digest)
        await asyncio.to_thread(self._check, row, path)
        await asyncio.to_thread(path.unlink)
