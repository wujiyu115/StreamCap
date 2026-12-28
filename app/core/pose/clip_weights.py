"""Load external CLIP weights from the old Hugging Face cache or a standalone file."""

import hashlib
import mmap
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .pose_params import MODELS_DIR

CLIP_CACHE_DIR = str(Path(os.environ.get("STREAMCAP_MODELS_DIR", "models")) / "clip")
CLIP_FILE = "open_clip_model.safetensors"
CLIP_REPO = "timm/vit_base_patch32_clip_224.openai"
CLIP_REVISION = "a6f597a30f7b82c51704746581f9a4e41421e878"
CLIP_SHA256 = "e6d1bd7789aa45192b3bf90570a789b478bae1b74ebcce7eddd908e83a2b7c31"
CLIP_SIZE = 605143284


def find_weights(cache_dir=None) -> Path | None:
    cache = Path(cache_dir or CLIP_CACHE_DIR)
    hub = cache / ("models--" + CLIP_REPO.replace("/", "--"))
    snapshot = hub / "snapshots" / CLIP_REVISION / CLIP_FILE
    candidates = (cache / CLIP_FILE, snapshot, hub / "blobs" / CLIP_SHA256)
    for path in candidates:
        if path.is_file():
            return path
    return next((p for p in hub.glob(f"snapshots/*/{CLIP_FILE}") if p.is_file()), None)


def weights_available(cache_dir=None) -> bool:
    path = find_weights(cache_dir)
    return path is not None and path.stat().st_size == CLIP_SIZE


@contextmanager
def clip_graphs(path: Path, options):
    # Graph initializers reference byte offsets in this exact file. Reject mismatched layouts.
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as weights:
        if len(weights) != CLIP_SIZE or hashlib.sha256(weights).hexdigest() != CLIP_SHA256:
            raise ValueError(f"CLIP 权重损坏或版本不匹配，请重新运行 scripts/download_clip_model.py ({path})")
        if hasattr(options, "add_external_initializers_from_files_in_memory"):
            options.add_external_initializers_from_files_in_memory([CLIP_FILE], [weights], [len(weights)])
            yield MODELS_DIR
            return
        # Python 3.10 uses ORT 1.23, which resolves external data next to the graph.
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("clip-text.onnx", "clip-visual.onnx"):
                shutil.copyfile(MODELS_DIR / name, Path(tmp) / name)
            try:
                os.link(path.resolve(), Path(tmp) / CLIP_FILE)
            except OSError:
                shutil.copyfile(path, Path(tmp) / CLIP_FILE)
            yield Path(tmp)
