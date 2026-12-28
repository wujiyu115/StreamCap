#!/usr/bin/env python
"""从 open_clip 导出 CLIP BPE 词表/merges/正则/bytes 为 gzip JSON。

用法（开发机，需要 .venv 里的 open_clip）:
    .venv/bin/python scripts/export_clip_vocab.py [输出路径]

默认写到 app/core/pose/models/bpe.json.gz。运行时 app/core/pose/clip_preprocess.py
只读这份导出文件，不依赖 torch/open_clip。词表按 ViT-B-32-quickgelu（openai
预处理/分词配置）导出；导出内容有变化时重跑本脚本并把新文件一起提交。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = PROJECT_ROOT / "app/core/pose/models/bpe.json.gz"
MODEL_NAME = "ViT-B-32-quickgelu"


def build_payload() -> dict:
    import open_clip
    from open_clip.tokenizer import default_bpe

    tok = open_clip.get_tokenizer(MODEL_NAME)
    bpe_path = Path(default_bpe())
    vocab = [None] * len(tok.encoder)
    for token, token_id in tok.encoder.items():
        vocab[token_id] = token
    merges = [
        list(pair)
        for pair, _ in sorted(tok.bpe_ranks.items(), key=lambda kv: kv[1])
    ]
    return {
        "source": {
            "model": MODEL_NAME,
            "open_clip": getattr(open_clip, "__version__", "unknown"),
            "bpe_file": bpe_path.name,
            "bpe_sha256": hashlib.sha256(bpe_path.read_bytes()).hexdigest(),
            "upstream": "https://github.com/openai/CLIP/blob/main/clip/bpe_simple_vocab_16e6.txt.gz",
            "script": "scripts/export_clip_vocab.py",
        },
        "context_length": tok.context_length,
        "clean": tok.clean_fn.__name__.removeprefix("_clean_"),
        "pat": tok.pat.pattern,
        "sot_token_id": tok.sot_token_id,
        "eot_token_id": tok.eot_token_id,
        # 原版把特殊词直接塞进 bpe 缓存（decode 未知特殊词），分词时原样命中
        "special_tokens": [tok.decoder[i] for i in tok.all_special_ids],
        # 下标即字节值：byte -> unicode 字符（CLIP 的 bytes_to_unicode）
        "byte_encoder": [tok.byte_encoder[b] for b in range(256)],
        "vocab": vocab,
        "merges": merges,
    }


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    payload = build_payload()
    raw = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        # filename="" 避免把输出路径写进 gzip 头：不同路径导出字节完全一致
        with gzip.GzipFile(
            filename="", fileobj=f, mode="wb", compresslevel=9, mtime=0
        ) as gz:
            gz.write(raw)
    print(
        f"已导出 {out}（{len(raw)} 字节 JSON -> {out.stat().st_size} 字节 gzip，"
        f"词表 {len(payload['vocab'])}，merges {len(payload['merges'])}）"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
