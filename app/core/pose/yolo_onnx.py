"""YOLOv8 ONNX Runtime（CPU）推理：预处理、会话执行、NMS 与坐标还原。

调用签名沿用 ``model(batch_frames, classes=[0], verbose=False, imgsz=...) -> results``，
每个元素是纯 numpy 的 :class:`FrameResult`，不再依赖 torch/ultralytics；仅支持 person（class 0）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# YOLOv8 letterbox 约定：填充到 stride 的整数倍，居中灰边。
_STRIDE = 32
_PAD_VALUE = 114
_DEFAULT_IMGSZ = 416
# 与原先 ultralytics YOLO() 默认预测参数保持一致（conf=0.25, iou=0.7, max_det=300）。
_BOX_CONF_THRESHOLD = 0.25
_NMS_IOU_THRESHOLD = 0.7
_MAX_DETECTIONS = 300
# 两个内置模型的输出通道数：yolov8n=4 box + 80 cls；yolov8n-pose=4 box + 1 score + 17×3 kpt。
_DETECT_CHANNELS = 84
_POSE_CHANNELS = 56
_KEYPOINTS = 17


@dataclass
class FrameResult:
    """单帧推理结果（纯 numpy）：框为原图像素坐标 xyxy，关键点为 (N, 17, 3)。"""

    orig_img: np.ndarray
    boxes: np.ndarray
    scores: np.ndarray
    keypoints: np.ndarray | None = None


def _letterbox_size(imgsz: int) -> int:
    size = int(imgsz)
    if size <= 0:
        raise ValueError(f"imgsz 必须为正整数，实际: {imgsz!r}")
    return max(_STRIDE, ((size + _STRIDE - 1) // _STRIDE) * _STRIDE)


def _letterbox(frame: np.ndarray, size: int, auto: bool):
    """等比缩放并居中灰边；auto=True 时只补到 stride 整数倍（同 ultralytics rect）。

    返回 (canvas, ratio, (pad_left, pad_top))。
    """
    h, w = frame.shape[:2]
    ratio = min(size / h, size / w)
    new_w, new_h = round(w * ratio), round(h * ratio)
    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR) if (new_w, new_h) != (w, h) else frame
    pad_w, pad_h = size - new_w, size - new_h
    if auto:
        pad_w, pad_h = pad_w % _STRIDE, pad_h % _STRIDE
    left, top = pad_w // 2, pad_h // 2
    canvas = np.full((new_h + pad_h, new_w + pad_w, 3), _PAD_VALUE, dtype=np.uint8)
    canvas[top : top + new_h, left : left + new_w] = resized
    return canvas, ratio, (left, top)


def _preprocess(frames: list[np.ndarray], imgsz: int):
    size = _letterbox_size(imgsz)
    normalized = []
    for frame in frames:
        frame = np.asarray(frame)
        if frame.ndim != 3 or frame.shape[2] != 3 or frame.shape[0] == 0 or frame.shape[1] == 0:
            raise ValueError(f"输入帧应为非空 HWC 三通道图像，实际 shape: {frame.shape}")
        normalized.append(frame)
    # 与原先 ultralytics 预测一致：同尺寸批量走最小矩形（rect），混尺寸回退正方形。
    auto = len({frame.shape[:2] for frame in normalized}) == 1
    targets, metas = [], []
    for frame in normalized:
        canvas, ratio, (left, top) = _letterbox(frame, size, auto)
        targets.append(canvas[:, :, ::-1].transpose(2, 0, 1))
        metas.append((frame.shape[0], frame.shape[1], ratio, left, top))
    batch = np.stack(targets).astype(np.float32)
    batch /= 255.0
    return np.ascontiguousarray(batch), metas


def _validate_output(outputs, batch_size: int, pose: bool) -> np.ndarray:
    if not isinstance(outputs, (list, tuple)) or len(outputs) != 1:
        count = len(outputs) if hasattr(outputs, "__len__") else 1
        raise ValueError(f"ONNX 模型应只返回 1 个输出，实际: {count}")
    out = np.asarray(outputs[0])
    if out.ndim != 3:
        raise ValueError(f"ONNX 输出应为 3 维 (batch, channels, anchors)，实际 shape: {out.shape}")
    if out.shape[0] != batch_size:
        raise ValueError(f"ONNX 输出 batch 与输入帧数不一致: {out.shape[0]} != {batch_size}")
    expected = _POSE_CHANNELS if pose else _DETECT_CHANNELS
    if out.shape[1] != expected:
        task = "姿态" if pose else "检测"
        raise ValueError(
            f"{task}模型输出通道数应为 {expected}，实际: {out.shape[1]}（模型文件与 enable_pose_detection 不匹配）"
        )
    if out.shape[2] <= 0:
        raise ValueError(f"ONNX 输出 anchors 数量非法: {out.shape}")
    if not np.isfinite(out).all():
        raise ValueError("ONNX 输出包含 NaN/Inf，拒绝继续识别")
    return out


def _empty_result(frame: np.ndarray, pose: bool) -> FrameResult:
    kpts = np.empty((0, _KEYPOINTS, 3), dtype=np.float32) if pose else None
    return FrameResult(frame, np.empty((0, 4), dtype=np.float32), np.empty((0,), dtype=np.float32), kpts)


def _decode_frame(
    pred: np.ndarray,
    frame: np.ndarray,
    meta: tuple[int, int, float, int, int],
    pose: bool,
) -> FrameResult:
    # pred: (channels, anchors) -> (anchors, channels)
    pred = np.asarray(pred).T
    if pose:
        kpts = pred[:, 5:].reshape(pred.shape[0], _KEYPOINTS, 3)
        scores = pred[:, 4]
        person = scores > _BOX_CONF_THRESHOLD
    else:
        kpts = None
        cls_scores = pred[:, 4:]
        scoring = cls_scores.max(axis=1)
        # 与 ultralytics 一致：先对 80 类取 argmax，再只留 person(class 0)，阈值严格 >0.25。
        person = (cls_scores.argmax(axis=1) == 0) & (scoring > _BOX_CONF_THRESHOLD)
        scores = scoring
    if not person.any():
        return _empty_result(frame, pose)
    xywh = pred[person, :4]
    scores = scores[person].astype(np.float32, copy=False)
    if kpts is not None:
        kpts = kpts[person]

    cx, cy, bw, bh = xywh.T
    x1, y1, x2, y2 = cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2
    nms_boxes = np.stack((x1, y1, bw, bh), axis=1).tolist()
    kept = cv2.dnn.NMSBoxes(nms_boxes, scores.tolist(), _BOX_CONF_THRESHOLD, _NMS_IOU_THRESHOLD)
    keep = np.asarray(kept, dtype=np.int64).reshape(-1)[:_MAX_DETECTIONS]
    if keep.size == 0:
        return _empty_result(frame, pose)

    boxes = np.stack((x1, y1, x2, y2), axis=1).astype(np.float32)[keep]
    scores = scores[keep]
    orig_h, orig_w, ratio, pad_x, pad_y = meta
    boxes[:, 0] = np.clip((boxes[:, 0] - pad_x) / ratio, 0.0, orig_w)
    boxes[:, 1] = np.clip((boxes[:, 1] - pad_y) / ratio, 0.0, orig_h)
    boxes[:, 2] = np.clip((boxes[:, 2] - pad_x) / ratio, 0.0, orig_w)
    boxes[:, 3] = np.clip((boxes[:, 3] - pad_y) / ratio, 0.0, orig_h)
    if kpts is not None:
        kpts = kpts[keep].astype(np.float32, copy=True)
        kpts[..., 0] = np.clip((kpts[..., 0] - pad_x) / ratio, 0.0, orig_w)
        kpts[..., 1] = np.clip((kpts[..., 1] - pad_y) / ratio, 0.0, orig_h)
    return FrameResult(frame, boxes, scores, kpts)


class YoloOnnxModel:
    """CPU ONNX Runtime 推理会话，接口对齐原 ultralytics ``model(...)`` 调用。"""

    def __init__(self, model_path: str, *, pose: bool = False, inference_threads: int = 0):
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(f"ONNX 模型文件不存在: {path}")
        import onnxruntime as ort

        options = ort.SessionOptions()
        threads = int(inference_threads)
        if threads > 0:
            options.intra_op_num_threads = threads
            options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
        inputs = self.session.get_inputs()
        if len(inputs) != 1:
            raise ValueError(f"ONNX 模型应只有 1 个输入，实际: {len(inputs)}")
        self.input_name = inputs[0].name
        self.model_path = str(path)
        self.pose = bool(pose)
        self.imgsz = _DEFAULT_IMGSZ

    def __call__(self, frames, classes=None, verbose=False, imgsz=None) -> list[FrameResult]:
        del verbose  # 保留原调用签名；ONNX Runtime 不需要该开关
        if classes is not None:
            ids = [classes] if isinstance(classes, (int, np.integer)) else list(classes)
            if [int(c) for c in ids] != [0]:
                raise ValueError(f"仅支持 classes=[0]（person），实际: {classes!r}")
        if isinstance(frames, np.ndarray):
            frames = [frames] if frames.ndim == 3 else list(frames)
        else:
            frames = list(frames)
        if not frames:
            return []
        size = int(imgsz) if imgsz is not None else self.imgsz
        batch, metas = _preprocess(frames, size)
        outputs = self.session.run(None, {self.input_name: batch})
        out = _validate_output(outputs, len(frames), self.pose)
        return [_decode_frame(out[i], frames[i], metas[i], self.pose) for i in range(len(frames))]
