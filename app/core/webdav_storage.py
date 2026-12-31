"""WebDAV credentials and archive policy share one atomically replaced rclone config."""

import configparser
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class StorageUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    url: str = Field(max_length=2048)
    username: str = Field(max_length=256)
    password: SecretStr = SecretStr('')
    collection_dir: str = Field(max_length=512)
    live_dir: str = Field(max_length=512)
    verify: bool
    delete_local: bool
    version: str


class StorageError(Exception):
    pass


def rclone_env():
    return {k: v for k, v in os.environ.items() if k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy')}


def _validate(url, directories):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.port == 0
                or parsed.username is not None or parsed.query or parsed.fragment or '\\' in url
                or any(c.isspace() for c in url) or '..' in unquote(parsed.path).split('/')):
            raise ValueError
    except ValueError:
        raise StorageError('storageInvalid') from None
    for directory in directories:
        if (any(c in directory for c in '\\:*?"<>|') or not directory.isprintable()
                or any(part in ('', '.', '..') or part != part.strip() or len(part.encode()) > 255
                       for part in directory.split('/'))):
            raise StorageError('storageInvalid')
    first, second = (path.casefold() + '/' for path in directories)
    if first.startswith(second) or second.startswith(first):
        raise StorageError('storageInvalid')


def read_config(path):
    config = configparser.ConfigParser(interpolation=None)
    if path.exists():
        try:
            config.read_string(path.read_text(encoding='utf-8'))
        except (configparser.Error, UnicodeError):
            raise StorageError('storageInvalid') from None
        if '115' not in config:
            raise StorageError('storageInvalid')
    else:
        config['115'] = {'type': 'webdav', 'vendor': 'other'}
    return config


def public_config(config):
    remote = config['115']
    verify = remote.get('sc_verify', 'true') == 'true'
    url = remote.get('url', '')
    dirs = (remote.get('sc_collection_dir', '抖音收藏'), remote.get('sc_live_dir', '抖音直播'))
    if url:
        _validate(url, dirs)
    return {
        'url': url, 'username': remote.get('user', ''), 'has_password': bool(remote.get('pass')),
        'collection_dir': dirs[0], 'live_dir': dirs[1], 'verify': verify,
        'delete_local': verify and remote.get('sc_delete_local', 'true') == 'true',
        'version': hashlib.sha256(str(sorted(remote.items())).encode()).hexdigest()[:16],
    }


def prepare(path, body):
    config = read_config(path)
    remote = config['115']
    previous = public_config(config)
    if previous['version'] != body.version:
        raise StorageError('settingsVersionMismatch')
    if remote.get('type') != 'webdav':
        raise StorageError('storageInvalid')
    url, username = body.url.strip(), body.username.strip()
    password = body.password.get_secret_value()
    dirs = (body.collection_dir.strip(), body.live_dir.strip())
    _validate(url, dirs)
    if (not username or not username.isprintable() or ':' in username or len(password) > 4096
            or any(c in password for c in '\r\n\x00')):
        raise StorageError('storageInvalid')
    if not password and (not previous['has_password'] or url != previous['url'] or username != previous['username']):
        raise StorageError('storagePasswordRequired')
    if not shutil.which('rclone'):
        raise StorageError('storageUnavailable')
    if password:
        result = subprocess.run(['rclone', 'obscure', '-'], input=password.encode() + b'\n', capture_output=True,
                                timeout=10, env=rclone_env(), check=False)
        if result.returncode or not result.stdout.strip():
            raise StorageError('storageUnavailable')
        remote['pass'] = result.stdout.decode().strip()
    remote.update(url=url, user=username, sc_collection_dir=dirs[0], sc_live_dir=dirs[1],
                  sc_verify=str(body.verify).lower(), sc_delete_local=str(body.verify and body.delete_local).lower())
    return config


@contextmanager
def temporary_config(path, config):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix=path.name + '.',
                                     delete=False) as out:
        tmp = Path(out.name)
        try:
            config.write(out)
            out.close()
            yield tmp
        finally:
            tmp.unlink(missing_ok=True)


def save(path, body):
    config = prepare(path, body)
    with temporary_config(path, config) as tmp:
        os.replace(tmp, path)
    return public_config(config)


def probe(path, body):
    config = prepare(path, body)
    settings = public_config(config)
    with temporary_config(path, config) as tmp, tempfile.TemporaryDirectory() as work:
        def run(*args, error='storageTestFailed'):
            try:
                result = subprocess.run(['rclone', '--config', str(tmp), '--retries=1', '--low-level-retries=1',
                                         '--contimeout=6s', '--timeout=12s', *args], env=rclone_env(),
                                        capture_output=True, timeout=25, check=False)
            except (OSError, subprocess.TimeoutExpired):
                raise StorageError(error) from None
            if result.returncode:
                raise StorageError(error)
            return result.stdout

        sample = Path(work) / f'StreamCap_test_{secrets.token_hex(12)}.txt'
        sample.write_bytes(secrets.token_hex(32).encode())
        for key in ('collection_dir', 'live_dir'):
            target = f'115:{settings[key]}/{sample.name}'
            run('copyto', str(sample), target, '--ignore-existing')
            try:
                stat = json.loads(run('lsjson', '--stat', target))
                if (not isinstance(stat, dict) or stat.get('Size') != 64
                        or run('cat', '--count=65', target) != sample.read_bytes()):
                    raise StorageError('storageTestFailed')
            except ValueError:
                raise StorageError('storageTestFailed') from None
            finally:
                run('deletefile', target, error='storageCleanupFailed')
