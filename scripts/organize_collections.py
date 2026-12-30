"""Preview or move verified 115 archives from <id>/ to <author>/<id>/ without re-downloading."""

import argparse
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

from app.core.collection_uploads import author_folder

ROOT = '115:抖音收藏'


def rclone(*args, allow_missing=False):
    env = {k: v for k, v in os.environ.items() if k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy')}
    result = subprocess.run(
        ['rclone', '--config', 'config/rclone-115.conf', '--retries=1', '--low-level-retries=1',
         '--contimeout=15s', '--timeout=90s', *args], env=env, capture_output=True, check=False,
    )
    if allow_missing and result.returncode in (3, 4):
        return None
    if result.returncode:
        raise SystemExit(f'rclone {args[0]} failed ({result.returncode}); check remote before retrying')
    return result.stdout


def matches(folder, manifest):
    files = json.loads(rclone('lsjson', folder))
    return bool(manifest) and not any(f['IsDir'] for f in files) and sorted(
        (f['Name'], f['Size']) for f in files
    ) == sorted((name, size) for name, size, _ in manifest)


def organize(apply=False):
    db = Path('config/douyin_collections.sqlite3').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(db, uri=True)) as conn:
        records = conn.execute('''SELECT id, author, manifest FROM history JOIN collection_uploads USING(id)
                                  WHERE uploaded=1 AND verified=1''').fetchall()
    old = {f['Name'] for f in json.loads(rclone('lsjson', ROOT, '--dirs-only')) if f['Name'].isdecimal()}
    moved = skipped = 0
    for ident, author, manifest in records:
        if ident not in old:
            continue
        source, target = f'{ROOT}/{ident}', f'{ROOT}/{author_folder(author)}/{ident}'
        files = json.loads(manifest)
        if rclone('lsjson', '--stat', target, allow_missing=True) is not None or not matches(source, files):
            print(f'Skipped {ident}: existing target or unexpected source contents')
            skipped += 1
            continue
        print(f'{"Move" if apply else "Preview"}: {source} -> {target}', flush=True)
        if apply:
            rclone('moveto', source, target, '--ignore-existing')
            if not matches(target, files) or rclone('lsjson', '--stat', source, allow_missing=True) is not None:
                raise SystemExit(f'Check move of {ident} before retrying')
        moved += 1
    print(f'{"Moved" if apply else "Planned"}: {moved}, skipped: {skipped}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Move matching folders (default: preview only)')
    organize(parser.parse_args().apply)
