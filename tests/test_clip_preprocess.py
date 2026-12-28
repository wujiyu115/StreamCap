"""离线 CLIP 预处理的纯逻辑测试（不依赖 torch/open_clip）。

跑法: .venv/bin/python -m pytest tests/test_clip_preprocess.py -v

golden 值由 open_clip.get_tokenizer('ViT-B-32-quickgelu') 与
create_model_and_transforms('ViT-B-32-quickgelu', pretrained='openai')
在离线机上逐元素对比生成；运行时实现只读 models/bpe.json.gz 和 Pillow/numpy，
测试通过内嵌 golden 守住与原版一致，不导入原版。
"""

import hashlib
import os
import subprocess
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.pose.clip_preprocess import preprocess, tokenize

CONTEXT_LENGTH = 77

# (prompt, 原版 open_clip 分词结果去掉尾部 padding 后的 ids)
TOKEN_GOLDEN = [
    (
        "a photo of a person wearing tight leggings",
        [49406, 320, 1125, 539, 320, 2533, 3309, 9123, 22895, 49407],
    ),
    # 空白折叠 + 小写 + HTML 实体二次反转义
    (
        "  A PHOTO of\t a Person &amp; Co.  ",
        [49406, 320, 1125, 539, 320, 2533, 261, 1320, 269, 49407],
    ),
    # ftfy 修复 mojibake + 重音字符
    (
        "\u00e2\u20ac\u0153smart quotes\u00e2\u20ac\x9d and caf\u00e9",
        [49406, 257, 4115, 5808, 257, 537, 15304, 49407],
    ),
    (
        "中文提示词：一个穿着紧身瑜伽裤的人",
        [
            49406, 19759, 255, 29032, 229, 162, 237, 238, 163, 97, 118, 164,
            107, 491, 281, 19759, 222, 19759, 103, 163, 102, 123, 163, 251,
            222, 163, 112, 100, 164, 118, 104, 163, 239, 250, 160, 120, 121,
            164, 96, 97, 163, 248, 226, 21078, 374, 49407,
        ],
    ),
    # 超长中文：截断到 77 且末位强制 eot
    (
        "一个穿着紧身瑜伽裤和运动上衣的人站在健身房里" * 10,
        [
            49406, 19759, 222, 19759, 103, 163, 102, 123, 163, 251, 222, 163,
            112, 100, 164, 118, 104, 163, 239, 250, 160, 120, 121, 164, 96,
            97, 161, 240, 234, 164, 123, 238, 161, 232, 101, 19759, 232, 164,
            94, 96, 163, 248, 226, 36839, 163, 104, 247, 37746, 101, 161, 223,
            98, 164, 118, 104, 162, 230, 123, 38283, 234, 19759, 222, 19759,
            103, 163, 102, 123, 163, 251, 222, 163, 112, 100, 164, 118, 104,
            49407,
        ],
    ),
    ("a <start_of_text> b", [49406, 320, 49406, 321, 49407]),
    ("", [49406, 49407]),
]


def _full_row(trimmed):
    row = np.zeros(CONTEXT_LENGTH, dtype=np.int64)
    row[: len(trimmed)] = trimmed
    return row


class TestTokenize:
    @pytest.mark.parametrize("prompt,expected_ids", TOKEN_GOLDEN)
    def test_matches_open_clip_golden(self, prompt, expected_ids):
        row = tokenize([prompt])
        assert row.dtype == np.int64
        assert row.shape == (1, CONTEXT_LENGTH)
        np.testing.assert_array_equal(row[0], _full_row(expected_ids))

    def test_batch_and_empty(self):
        prompts = [p for p, _ in TOKEN_GOLDEN[:3]]
        batch = tokenize(prompts)
        assert batch.shape == (3, CONTEXT_LENGTH)
        assert batch.dtype == np.int64
        for i, (_, expected_ids) in enumerate(TOKEN_GOLDEN[:3]):
            np.testing.assert_array_equal(batch[i], _full_row(expected_ids))
        empty = tokenize([])
        assert empty.shape == (0, CONTEXT_LENGTH)
        assert empty.dtype == np.int64

    def test_long_prompt_truncates_with_eot(self):
        row = tokenize(["word " * 200])[0]
        assert row.shape == (CONTEXT_LENGTH,)
        assert row[0] == 49406
        assert row[-1] == 49407
        assert np.all(row != 0)


# 原版 openai 预处理输出 golden（deterministic 帧 -> [1,3,224,224] float32）
# 每项: 帧名, 生成函数参数, 期望 sha256(out.tobytes()), 抽样点期望值
PREPROCESS_GOLDEN = [
    (
        "gradient_360x640",
        ("gradient", 360, 640),
        "27dc1bd04ba302a76d1a4d66b80924c9b525b136ab3aac74e89d159a56ee26dc",
        {
            (0, 0, 0, 0): -1.5440893173217773,
            (0, 0, 0, 223): -0.8725616335868835,
            (0, 1, 111, 111): 0.15388943254947662,
            (0, 2, 223, 223): 1.3495733737945557,
        },
    ),
    (
        "random_480x640",
        ("random", 480, 640),
        "52943ca35d0590d83a058ddf0063b74925375d1aed3506b68d92b30ed0eb5a5e",
        {
            (0, 0, 0, 0): 1.0252337455749512,
            (0, 0, 0, 223): 0.33910778164863586,
            (0, 1, 111, 111): -0.2963435649871826,
            (0, 2, 223, 223): 0.7096704840660095,
        },
    ),
    (
        "random_223x225",
        ("random", 223, 225),
        "21f783f7df78a0390ca03b57e1a6c72d52e8c01abf82004bc6a974cc6bb823cd",
        {
            (0, 0, 0, 0): -1.2813175916671753,
            (0, 0, 0, 223): 0.9814385175704956,
            (0, 1, 111, 111): 0.43903711438179016,
            (0, 2, 223, 223): 0.5674698352813721,
        },
    ),
    (
        "odd_361x641",
        ("gradient", 361, 641),
        "4448b768992dd62fda6460b5372dc808f260be94fc46c889bdd078c55aaac72f",
        {
            (0, 0, 0, 0): -1.5440893173217773,
            (0, 0, 0, 223): -0.8725616335868835,
            (0, 1, 111, 111): 0.13888166844844818,
            (0, 2, 223, 223): 1.3353533744812012,
        },
    ),
]


def _gradient_frame(h, w):
    yy, xx = np.mgrid[0:h, 0:w]
    return np.stack(
        [
            xx * 255 // max(w - 1, 1),
            yy * 255 // max(h - 1, 1),
            (xx + yy) * 127 // max(h + w - 2, 1),
        ],
        axis=-1,
    ).astype(np.uint8)


def _golden_frames():
    # random 帧按 golden 生成顺序共用同一 random stream
    rng = np.random.default_rng(123)
    frames = {}
    for name, spec, _, _ in PREPROCESS_GOLDEN:
        kind, h, w = spec
        if kind == "gradient":
            frames[name] = _gradient_frame(h, w)
        else:
            frames[name] = rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)
    return frames


class TestPreprocess:
    def test_matches_open_clip_golden(self):
        frames = _golden_frames()
        for name, _, digest, samples in PREPROCESS_GOLDEN:
            out = preprocess(frames[name])
            assert out.shape == (1, 3, 224, 224)
            assert out.dtype == np.float32
            assert hashlib.sha256(out.tobytes()).hexdigest() == digest, name
            for index, expected in samples.items():
                assert float(out[index]) == expected, (name, index)

    def test_bgr_to_rgb_and_normalize(self):
        # 纯蓝 BGR(255,0,0) -> RGB (0,0,255)：R 通道低、B 通道高
        frame = np.zeros((224, 224, 3), dtype=np.uint8)
        frame[:, :, 0] = 255
        out = preprocess(frame)
        mean = (0.48145466, 0.4578275, 0.40821073)
        std = (0.26862954, 0.26130258, 0.27577711)
        expected_rgb = np.array(
            [(0 - mean[0]) / std[0], (0 - mean[1]) / std[1], (255 / 255 - mean[2]) / std[2]],
            dtype=np.float32,
        )
        for c in range(3):
            np.testing.assert_allclose(out[0, c], expected_rgb[c], atol=0, rtol=0)

    def test_shortest_side_resize_and_center_crop(self):
        # 600x300(横) 短边缩到 224 -> 448x224，中心裁剪取左右各 112：
        # 原本三等分的红/绿/蓝在输出里仍按左中右排列（中间绿带被保留在中心）
        frame = np.zeros((300, 600, 3), dtype=np.uint8)
        frame[:, :200, 2] = 255  # 左侧红（BGR）
        frame[:, 200:400, 1] = 255  # 中间绿
        frame[:, 400:, 0] = 255  # 右侧蓝
        out = preprocess(frame)
        for x, channel in [(10, 0), (111, 1), (210, 2)]:
            assert out[0, channel, 111, x] > 1.0, (x, channel)
            for other in range(3):
                if other != channel:
                    assert out[0, other, 111, x] < 0.0, (x, other)

    def test_does_not_import_torch_or_open_clip(self):
        code = (
            "import sys\n"
            "sys.modules['torch'] = None\n"
            "sys.modules['open_clip'] = None\n"
            "sys.modules['torchvision'] = None\n"
            "import numpy as np\n"
            "from app.core.pose.clip_preprocess import preprocess, tokenize\n"
            "assert tokenize(['a cat']).shape == (1, 77)\n"
            "assert preprocess(np.zeros((240, 320, 3), dtype=np.uint8)).shape == (1, 3, 224, 224)\n"
        )
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=root, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
