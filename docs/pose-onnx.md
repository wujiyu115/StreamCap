# ONNX 人体识别与 CLIP 维护

运行镜像只依赖 CPU ONNX Runtime，不安装 PyTorch、TorchVision、Ultralytics 或 OpenCLIP。
两个 YOLO 检测/姿态图和两个 CLIP 计算图放在 `app/core/pose/models/`。

## 文件

- `yolov8n.onnx` / `yolov8n-pose.onnx`：opset 17，动态批量和动态高宽，输出检测 84 通道或姿态 56 通道。只支持人物类。
- `clip-text.onnx` / `clip-visual.onnx`：OpenAI `ViT-B-32-quickgelu`，FP32。两个计算图不含权重，通过字节偏移引用外置的 `open_clip_model.safetensors`；这保留了原 Hugging Face 缓存的 605 MB 权重。
- `bpe.json.gz`：CLIP 分词词表、合并规则、正则和字节映射。

自定义 YOLO 模型需要使用相同输出格式；不兼容模型和错误任务类型会让任务失败并保留原片。该版本不提供旧 `.pt` 自定义模型兼容。

## 下载和校验 CLIP 权重

```bash
python scripts/download_clip_model.py
```

默认目录是 `models/clip/`（容器内 `/app/models/clip/`）。脚本会校验已有文件；不存在或损坏时从 `HF_ENDPOINT`（默认 `https://hf-mirror.com`）下载并原子替换。Hugging Face 官方地址可用 `HF_ENDPOINT=https://huggingface.co`。文件大小 605,143,284 字节，SHA256 `e6d1bd7789aa45192b3bf90570a789b478bae1b74ebcce7eddd908e83a2b7c31`。

缺少权重时跳过 CLIP 过滤并提示。模型损坏、推理失败、抽帧失败或切割失败会保留原片并标记任务失败。正常扫描后无片段时仍按「没产出片段时保留原视频」设置处理。

Python 3.11+ 使用 ONNX Runtime 1.24.4 从内存只读映射权重；Python 3.10 使用 1.23.2，将计算图复制到临时目录并硬链接/复制权重。不要用软链接替代：ORT 的外部数据路径校验会拒绝。

## 重新导出（仅开发时需要旧依赖）

导出不在运行镜像中执行，需要带 `torch`、`ultralytics`、`open_clip_torch` 和 `onnx` 的开发环境：

```bash
python scripts/export_yolo_onnx.py
python scripts/export_clip_vocab.py
python scripts/download_clip_model.py
python scripts/export_clip_onnx.py
```

导出脚本要求原始 OpenAI FP32 权重，否则报错。CLIP 加载时也校验权重内容，避免仅大小正确但内容损坏的文件被用于错误的字节偏移。

## 回归测试

```bash
PYTHONPATH=/path/to/onnxruntime python -m pytest tests/ -v
```

`test_onnx_detector.py` 校验预处理、80 类筛选、NMS、错误模型通道、尾批和关键点。`test_clip_preprocess.py` 对照 OpenCLIP 的词表与预处理 golden。`test_pose_keep_original.py` / `test_clip_gate.py` 守住故障时不删原片和任务失败上报。真实 CLIP 回归需安装外置权重。
