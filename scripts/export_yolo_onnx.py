#!/usr/bin/env python
"""把项目自带的 Ultralytics .pt 权重导出为同名 .onnx（离线，仅导出时用 .venv 的 PyTorch/ultralytics）。

导出图为 opset 17 + 动态 batch/height/width，供 app/core/pose/yolo_onnx.py 用 CPU ONNX Runtime 推理。
.pt 保留作为导出源，运行时不依赖 torch/ultralytics。

用法:
    python scripts/export_yolo_onnx.py [path/to/yolov8n.pt ...]

离线导出环境见 docs/pose-onnx.md。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 禁止 ultralytics 在缺依赖时尝试联网安装/自动升级（导出必须离线可控）。
os.environ["YOLO_AUTOINSTALL"] = "false"
os.environ.setdefault("YOLO_OFFLINE", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODELS = [
    PROJECT_ROOT / "app" / "core" / "pose" / "models" / "yolov8n.pt",
    PROJECT_ROOT / "app" / "core" / "pose" / "models" / "yolov8n-pose.pt",
]

_OPSET = 17
_EXAMPLE_IMGSZ = 416  # 仅作导出示例输入；dynamic_axes 让 ONNX 支持任意 32 倍数尺寸与 batch


def export_one(source: Path) -> Path:
    import torch
    from ultralytics import YOLO
    from ultralytics.nn.modules.head import Detect

    source = source.resolve()
    if not source.is_file():
        raise FileNotFoundError(f"权重文件不存在: {source}")
    target = source.with_suffix(".onnx")

    model = YOLO(str(source)).model.cpu().eval().fuse()
    for module in model.modules():
        if isinstance(module, Detect):
            module.dynamic = True
            module.export = True
            module.format = "onnx"

    dummy = torch.zeros(1, 3, _EXAMPLE_IMGSZ, _EXAMPLE_IMGSZ)
    with torch.no_grad():
        torch.onnx.export(
            model,
            dummy,
            str(target),
            opset_version=_OPSET,
            dynamo=False,
            do_constant_folding=True,
            input_names=["images"],
            output_names=["output0"],
            dynamic_axes={
                "images": {0: "batch", 2: "height", 3: "width"},
                "output0": {0: "batch", 2: "anchors"},
            },
        )
    return target


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    sources = [Path(a) for a in args] if args else DEFAULT_MODELS
    for source in sources:
        target = export_one(source)
        print(f"已导出: {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
