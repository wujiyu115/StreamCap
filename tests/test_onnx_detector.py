"""CPU ONNX Runtime 人体检测器：预处理、后处理、输出校验与真模型冒烟。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.core.pose.detector import Detector
from app.core.pose.pose_params import PoseParams
from app.core.pose.yolo_onnx import (
    FrameResult,
    YoloOnnxModel,
    _decode_frame,
    _letterbox,
    _preprocess,
    _validate_output,
)

MODELS_DIR = Path(__file__).resolve().parents[1] / "app" / "core" / "pose" / "models"


def test_letterbox_rect_and_square_geometry():
    frame = np.zeros((1080, 810, 3), dtype=np.uint8)

    canvas, ratio, (left, top) = _letterbox(frame, 416, auto=True)
    # 长边缩到 416，短边 312 再补到 stride=32 的整数倍 320
    assert canvas.shape == (416, 320, 3)
    assert ratio == pytest.approx(416 / 1080)
    assert (left, top) == (4, 0)
    assert (canvas[0, 0] == 114).all()

    square, _, (left, top) = _letterbox(frame, 416, auto=False)
    assert square.shape == (416, 416, 3)
    assert (left, top) == (52, 0)


def test_preprocess_bgr_to_rgb_scaling_and_mixed_size_fallback():
    blue_bgr = np.zeros((64, 96, 3), dtype=np.uint8)
    blue_bgr[:, :, 0] = 255  # BGR 蓝色

    batch, metas = _preprocess([blue_bgr], 64)
    assert batch.dtype == np.float32
    assert batch.shape == (1, 3, 64, 64)
    assert batch.min() >= 0.0
    assert batch.max() <= 1.0
    # BGR -> RGB 后蓝色落在最后一个通道（中心像素一定在缩放后的图像内）
    assert batch[0, 2, 32, 32] == pytest.approx(1.0)
    assert batch[0, 0, 32, 32] == pytest.approx(0.0)
    assert metas[0][:2] == (64, 96)

    other = np.zeros((64, 48, 3), dtype=np.uint8)
    mixed_batch, _ = _preprocess([blue_bgr, other], 64)
    assert mixed_batch.shape == (2, 3, 64, 64)


def test_decode_detection_filters_person_class_nms_and_unpads():
    frame = np.zeros((380, 400, 3), dtype=np.uint8)
    pred = np.zeros((84, 6), dtype=np.float32)
    # 0/1: 两个高 IoU 的 person 框，只保留高分那个
    pred[:4, 0] = (100, 100, 40, 40)
    pred[4, 0] = 0.9
    pred[:4, 1] = (102, 102, 40, 40)
    pred[4, 1] = 0.8
    # 2: 远处 person 框，x2/y2 超出原图会被裁剪
    pred[:4, 2] = (200, 200, 40, 40)
    pred[4, 2] = 0.6
    # 3: class 1 分数更高，argmax 不是 person，不进入结果
    pred[:4, 3] = (320, 320, 40, 40)
    pred[4, 3] = 0.01
    pred[5, 3] = 0.95
    # 4: person 0.9 但 class 2 更高 0.95，先 argmax 再筛人仍然丢弃
    pred[:4, 4] = (300, 100, 20, 20)
    pred[4, 4] = 0.9
    pred[6, 4] = 0.95
    # 5: person 分数恰为 0.25，阈值严格 >0.25 应丢弃
    pred[:4, 5] = (20, 300, 20, 20)
    pred[4, 5] = 0.25

    meta = (380, 400, 0.5, 10, 20)
    result = _decode_frame(pred, frame, meta, pose=False)

    assert result.keypoints is None
    assert result.boxes.shape == (2, 4)
    assert result.scores.tolist() == pytest.approx([0.9, 0.6], abs=1e-6)
    # 去 pad：x=(x_lb-10)/0.5，y=(y_lb-20)/0.5；越界坐标裁剪到原图
    np.testing.assert_allclose(result.boxes[0], [140, 120, 220, 200], atol=1e-3)
    np.testing.assert_allclose(result.boxes[1], [340, 320, 400, 380], atol=1e-3)


def test_decode_pose_scales_keypoints_and_drops_low_score():
    frame = np.zeros((300, 400, 3), dtype=np.uint8)
    pred = np.zeros((56, 2), dtype=np.float32)
    pred[:4, 0] = (120, 160, 40, 60)
    pred[4, 0] = 0.8
    kpts = np.zeros((17, 3), dtype=np.float32)
    for k in range(17):
        kpts[k] = (50 + k, 100 + k, 0.05 * k)
    pred[5:, 0] = kpts.reshape(-1)
    pred[:4, 1] = (120, 160, 40, 60)
    pred[4, 1] = 0.1  # 低于 0.25 的框丢弃

    meta = (300, 400, 0.5, 10, 20)
    result = _decode_frame(pred, frame, meta, pose=True)

    assert result.boxes.shape == (1, 4)
    np.testing.assert_allclose(result.boxes[0], [180, 220, 260, 300], atol=1e-3)
    assert result.keypoints is not None
    assert result.keypoints.shape == (1, 17, 3)
    for k in range(17):
        x, y, conf = result.keypoints[0, k]
        assert x == pytest.approx((50 + k - 10) / 0.5, abs=1e-3)
        assert y == pytest.approx((100 + k - 20) / 0.5, abs=1e-3)
        assert conf == pytest.approx(0.05 * k, abs=1e-6)


@pytest.mark.parametrize(
    ("outputs", "batch_size", "pose"),
    [
        ([], 1, False),
        ([np.zeros((1, 84, 10)), np.zeros((1, 84, 10))], 1, False),
        ([np.zeros((1, 84))], 1, False),
        ([np.zeros((2, 84, 10))], 1, False),
        ([np.zeros((1, 84, 0))], 1, False),
        ([np.zeros((1, 4, 10))], 1, False),
        ([np.zeros((1, 56, 10))], 1, False),
        ([np.zeros((1, 84, 10))], 1, True),
        ([np.zeros((1, 55, 10))], 1, True),
    ],
)
def test_validate_output_rejects_bad_shape_or_mismatched_model(outputs, batch_size, pose):
    with pytest.raises(ValueError):
        _validate_output(outputs, batch_size, pose)


def test_validate_output_accepts_valid_and_rejects_non_finite():
    detect = np.zeros((2, 84, 10), dtype=np.float32)
    assert _validate_output([detect], 2, False).shape == (2, 84, 10)

    pose = np.zeros((1, 56, 10), dtype=np.float32)
    assert _validate_output([pose], 1, True).shape == (1, 56, 10)

    bad = pose.copy()
    bad[0, 10, 3] = np.inf
    with pytest.raises(ValueError, match="NaN/Inf"):
        _validate_output([bad], 1, True)


class _FakeSession:
    def __init__(self, outputs):
        self.outputs = outputs

    def run(self, _output_names, feeds):
        return self.outputs


def test_call_raises_on_non_finite_output():
    model = YoloOnnxModel.__new__(YoloOnnxModel)
    model.session = _FakeSession([np.full((1, 84, 10), np.nan, dtype=np.float32)])
    model.input_name = "images"
    model.pose = False
    model.imgsz = 64

    with pytest.raises(ValueError, match="NaN/Inf"):
        model([np.zeros((32, 32, 3), dtype=np.uint8)], classes=[0], verbose=False, imgsz=64)


def test_call_rejects_non_person_classes():
    model = YoloOnnxModel.__new__(YoloOnnxModel)
    model.session = _FakeSession([np.zeros((1, 84, 10), dtype=np.float32)])
    model.input_name = "images"
    model.pose = False
    model.imgsz = 64

    with pytest.raises(ValueError, match="classes"):
        model([np.zeros((32, 32, 3), dtype=np.uint8)], classes=[1], imgsz=64)


def test_real_wrong_model_task_raises_instead_of_no_person():
    frame = np.zeros((32, 32, 3), dtype=np.uint8)
    pose_as_detect = YoloOnnxModel(str(MODELS_DIR / "yolov8n-pose.onnx"), pose=False)
    with pytest.raises(ValueError, match="通道数"):
        pose_as_detect([frame], classes=[0], imgsz=64)

    detect_as_pose = YoloOnnxModel(str(MODELS_DIR / "yolov8n.onnx"), pose=True)
    with pytest.raises(ValueError, match="通道数"):
        detect_as_pose([frame], classes=[0], imgsz=64)


def test_check_person_numpy_result_detection_and_pose_filter():
    img = np.zeros((100, 100, 3), dtype=np.uint8)
    detect = Detector(PoseParams(enable_pose_detection=False, person_min_ratio=0.2))

    empty = FrameResult(img, np.empty((0, 4), np.float32), np.empty((0,), np.float32), None)
    assert detect.check_person(empty) == (False, img, 0, None, None)

    boxes = np.array([[0, 0, 80, 80], [10, 10, 30, 30]], dtype=np.float32)
    result = FrameResult(img, boxes, np.array([0.9, 0.8], np.float32), None)
    hit, out_img, ratio, coords, kp = detect.check_person(result)
    assert hit is True
    assert out_img is img
    assert kp is None
    assert ratio == pytest.approx(0.64)
    np.testing.assert_allclose(coords, [0, 0, 80, 80])

    small = FrameResult(img, np.array([[0, 0, 10, 10]], np.float32), np.array([0.9]), None)
    assert detect.check_person(small)[0] is False

    pose = Detector(
        PoseParams(
            enable_pose_detection=True,
            pose_filter="standing",
            confidence_threshold=0.5,
            person_min_ratio=0.2,
        )
    )

    def make_kpts(knee, ankle):
        kp = np.zeros((17, 3), dtype=np.float32)
        for idx, (x, y) in {
            5: (50, 10),
            6: (50, 10),
            11: (50, 100),
            12: (50, 100),
            13: knee,
            14: knee,
            15: ankle,
            16: ankle,
        }.items():
            kp[idx] = (x, y, 0.9)
        return kp

    standing = make_kpts((50, 190), (50, 280))
    r = FrameResult(img, boxes, np.array([0.9, 0.8], np.float32), standing[None, ...])
    assert pose.check_person(r)[0] is True

    sitting = make_kpts((140, 100), (140, 190))
    r = FrameResult(img, boxes, np.array([0.9, 0.8], np.float32), sitting[None, ...])
    assert pose.check_person(r)[0] is False


@pytest.mark.parametrize(
    ("enable_pose", "filename"),
    [(False, "yolov8n.onnx"), (True, "yolov8n-pose.onnx")],
)
def test_detector_real_onnx_models_support_tail_batch_and_imgsz(enable_pose, filename):
    model_path = str(MODELS_DIR / filename)
    params = PoseParams(
        enable_pose_detection=enable_pose,
        model_path=model_path,
        pose_model_path=model_path,
        pose_filter="none",
    )
    detector = Detector(params)
    model = detector.load_models()
    assert isinstance(model, YoloOnnxModel)

    frame_a = np.zeros((64, 96, 3), dtype=np.uint8)
    frame_b = np.full((64, 96, 3), 127, dtype=np.uint8)
    for frames, imgsz in [
        ([frame_a], 128),
        ([frame_a, frame_b], 160),
        ([frame_a, frame_b, frame_a], 128),
        ([frame_a, frame_b], 128),
    ]:
        results = model(frames, classes=[0], verbose=False, imgsz=imgsz)
        assert len(results) == len(frames)
        for result in results:
            assert result.orig_img.shape == frames[0].shape
            assert result.boxes.ndim == 2
            assert result.boxes.shape[1] == 4
            assert result.scores.shape == (result.boxes.shape[0],)
            if enable_pose:
                assert result.keypoints is not None
                assert result.keypoints.shape[1:] == (17, 3)
                assert result.keypoints.shape[0] == result.boxes.shape[0]
            else:
                assert result.keypoints is None
            detect_out = detector.check_person(result)
            assert len(detect_out) == 5
