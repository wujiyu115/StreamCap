#!/usr/bin/env python
"""Fetch the pinned CLIP weights or reuse the existing local OpenCLIP cache."""

import hashlib
import os
import sys
import tempfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.pose.clip_weights import (
    CLIP_CACHE_DIR,
    CLIP_FILE,
    CLIP_REPO,
    CLIP_REVISION,
    CLIP_SHA256,
    CLIP_SIZE,
    find_weights,
)


def download(cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    existing = find_weights(cache)
    if existing and existing.stat().st_size == CLIP_SIZE:
        digest = hashlib.sha256()
        with existing.open('rb') as src:
            for block in iter(lambda: src.read(1024 * 1024), b''):
                digest.update(block)
        if digest.hexdigest() == CLIP_SHA256:
            return existing

    endpoint = os.environ.get('HF_ENDPOINT', 'https://hf-mirror.com').rstrip('/')
    url = f'{endpoint}/{CLIP_REPO}/resolve/{CLIP_REVISION}/{CLIP_FILE}'
    target = cache / CLIP_FILE
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as dst:
        partial = Path(dst.name)
    try:
        with httpx.stream('GET', url, follow_redirects=True, timeout=90) as response, partial.open('wb') as dst:
            response.raise_for_status()
            for block in response.iter_bytes(1024 * 1024):
                if dst.tell() + len(block) > CLIP_SIZE:
                    raise ValueError('CLIP 权重文件过大')
                dst.write(block)
                digest.update(block)
        if digest.hexdigest() != CLIP_SHA256:
            raise ValueError('CLIP 权重校验失败，原文件未更改')
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


if __name__ == '__main__':
    directory = Path(sys.argv[1] if len(sys.argv) > 1 else CLIP_CACHE_DIR)
    print(f'检查或下载 CLIP 权重到 {directory}，约 605 MB')
    print(f'已校验 {download(directory)}')
