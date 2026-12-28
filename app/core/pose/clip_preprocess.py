"""离线 CLIP 预处理（ViT-B-32-quickgelu / openai）：分词 + 图像变换。

不依赖 torch/open_clip，只读同目录 models/bpe.json.gz（由
scripts/export_clip_vocab.py 从 open_clip.tokenizer.SimpleTokenizer 离线导出
的词表/merges/正则/bytes）。语义与 open_clip 的 SimpleTokenizer（clean='lower'）
和 openai 预处理链（短边 bicubic 缩放 224 → 中心裁剪 224 → /255 → Normalize）
逐元素一致，供 ONNX 推理直接吃 numpy。
"""

from __future__ import annotations

import gzip
import html
import json
from functools import lru_cache
from pathlib import Path

import ftfy
import numpy as np
import regex as re
from PIL import Image

BPE_PATH = Path(__file__).resolve().parent / "models" / "bpe.json.gz"

# openai 预处理常量（open_clip.constants.OPENAI_DATASET_MEAN/STD，RGB 顺序）
IMAGE_SIZE = 224
_MEAN = np.array((0.48145466, 0.4578275, 0.40821073), dtype=np.float32)
_STD = np.array((0.26862954, 0.26130258, 0.27577711), dtype=np.float32)


class _BpeTokenizer:
    """open_clip SimpleTokenizer 的纯 numpy 复刻（只保留 encode 路径）。"""

    def __init__(self, data: dict):
        self.context_length = int(data["context_length"])
        self.sot_token_id = int(data["sot_token_id"])
        self.eot_token_id = int(data["eot_token_id"])
        self.pat = re.compile(data["pat"], re.IGNORECASE)
        self.byte_encoder = dict(enumerate(data["byte_encoder"]))
        self.encoder = {token: idx for idx, token in enumerate(data["vocab"])}
        self.bpe_ranks = {tuple(pair): rank for rank, pair in enumerate(data["merges"])}
        self.cache: dict[str, str] = {t: t for t in data["special_tokens"]}
        if data["clean"] != "lower":
            raise ValueError(f"unsupported clean fn: {data['clean']}")

    def _clean(self, text: str) -> str:
        text = ftfy.fix_text(text)
        text = html.unescape(html.unescape(text))
        text = " ".join(text.split()).strip()
        return text.lower()

    def _bpe(self, token: str) -> str:
        if token in self.cache:
            return self.cache[token]
        word = tuple(token[:-1]) + (token[-1] + "</w>",)
        pairs = _get_pairs(word)
        if not pairs:
            return token + "</w>"
        while True:
            bigram = min(pairs, key=lambda pair: self.bpe_ranks.get(pair, float("inf")))
            if bigram not in self.bpe_ranks:
                break
            first, second = bigram
            new_word: list[str] = []
            i = 0
            while i < len(word):
                try:
                    j = word.index(first, i)
                except ValueError:
                    new_word.extend(word[i:])
                    break
                new_word.extend(word[i:j])
                i = j
                if i < len(word) - 1 and word[i + 1] == second:
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = tuple(new_word)
            if len(word) == 1:
                break
            pairs = _get_pairs(word)
        result = " ".join(word)
        self.cache[token] = result
        return result

    def encode(self, text: str) -> list[int]:
        tokens: list[int] = []
        for token in self.pat.findall(self._clean(text)):
            token = "".join(self.byte_encoder[b] for b in token.encode("utf-8"))
            tokens.extend(
                self.encoder[piece] for piece in self._bpe(token).split(" ")
            )
        return tokens


def _get_pairs(word: tuple[str, ...]) -> set[tuple[str, str]]:
    return set(zip(word, word[1:]))


@lru_cache(maxsize=1)
def _tokenizer() -> _BpeTokenizer:
    with gzip.open(BPE_PATH, "rt", encoding="utf-8") as f:
        return _BpeTokenizer(json.load(f))


def tokenize(prompts: list[str]) -> np.ndarray:
    """CLIP 分词：list[str] -> int64[B, 77]（sot/eot 包裹，超长截断末位补 eot）。"""
    tok = _tokenizer()
    result = np.zeros((len(prompts), tok.context_length), dtype=np.int64)
    for row, text in enumerate(prompts):
        ids = [tok.sot_token_id, *tok.encode(text), tok.eot_token_id]
        if len(ids) > tok.context_length:
            ids = ids[: tok.context_length]
            ids[-1] = tok.eot_token_id
        result[row, : len(ids)] = ids
    return result


def preprocess(frame_bgr: np.ndarray) -> np.ndarray:
    """CLIP 图像预处理：uint8 BGR 帧 -> float32[1, 3, 224, 224]。"""
    rgb = np.ascontiguousarray(frame_bgr[:, :, ::-1])
    image = Image.fromarray(rgb)
    w, h = image.size
    # 与 torchvision Resize(224, BICUBIC) 一致：短边缩到 224，长边按比例向下取整
    if w <= h:
        new_w, new_h = IMAGE_SIZE, int(IMAGE_SIZE * h / w)
    else:
        new_w, new_h = int(IMAGE_SIZE * w / h), IMAGE_SIZE
    if (w, h) != (new_w, new_h):
        image = image.resize((new_w, new_h), Image.BICUBIC)
    # 与 torchvision CenterCrop(224) 一致：round((size - 224) / 2)
    left = int(round((image.width - IMAGE_SIZE) / 2.0))
    top = int(round((image.height - IMAGE_SIZE) / 2.0))
    image = image.crop((left, top, left + IMAGE_SIZE, top + IMAGE_SIZE))
    x = np.asarray(image, dtype=np.float32) / np.float32(255.0)
    x = (x - _MEAN) / _STD
    return np.ascontiguousarray(x.transpose(2, 0, 1)[None], dtype=np.float32)
