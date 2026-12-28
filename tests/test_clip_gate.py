"""视频处理闸门集成测试：CLIP 判定对切割/删除路径的影响。

fake detector/model（无 torch 依赖），跑法:
.venv/bin/python -m pytest tests/test_clip_gate.py -v
"""

import os
import shutil
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.pose import video_processor as vp
from app.core.pose.pose_params import PoseParams


def _make_video(tmp_path, name="v.mp4", frames=300, fps=30):
    """合成一段小 mp4（lavfi testsrc），返回路径。"""
    import ffmpeg

    path = str(tmp_path / name)
    (
        ffmpeg.input(
            f"testsrc=size=320x240:rate={fps}",
            format="lavfi",
        )
        .output(path, t=frames / fps, pix_fmt="yuv420p")
        .overwrite_output()
        .run(capture_stdout=True, capture_stderr=True)
    )
    return path


class _FakeClipFilter:
    """可编程的 CLIP 分类器替身。"""

    def __init__(self, verdicts):
        self.verdicts = list(verdicts)
        self.calls = []

    def classify(self, crop_bgr):
        self.calls.append(crop_bgr.shape)
        v = self.verdicts.pop(0) if self.verdicts else {"is_positive": True}
        return {
            "pos_prob": 0.9 if v["is_positive"] else 0.1,
            "is_positive": v["is_positive"],
            "prompt_sims": {},
        }


def _fake_result(keypoints_conf=0.9, with_kp=True):
    """冒充 ultralytics 的单帧结果：一个人体框 + 关键点。"""
    kp = np.zeros((17, 3), dtype=float)
    for idx in (11, 12, 13, 14, 15, 16):
        kp[idx] = (100 + idx, 100 + idx * 10, keypoints_conf)
    boxes = SimpleNamespace(
        xyxy=SimpleNamespace(
            cpu=lambda: SimpleNamespace(
                numpy=lambda: np.array([[80, 60, 240, 220]], dtype=float)
            )
        )
    )
    result = SimpleNamespace(
        orig_img=np.zeros((240, 320, 3), dtype=np.uint8),
        boxes=boxes,
        keypoints=SimpleNamespace(
            data=SimpleNamespace(
                cpu=lambda: SimpleNamespace(numpy=lambda: kp[None, :, :])
            )
        )
        if with_kp
        else None,
        summary=lambda: [{"name": "person"}],
    )
    return result


def _build_processor(tmp_path, clip_enabled, fake_filter, params_overrides=None):
    overrides = {
        "clip_filter_enabled": clip_enabled,
        "delete_original_video": False,
        "move_output_to_input": False,
        "video_output_dir": str(tmp_path / "out"),
        "inference_threads": 2,
        "min_segment_seconds": 1.0,
        "merge_threshold_seconds": 5.0,
        "frame_seconds": 1.0,
        "imgsz": 64,
        "batch_size": 4,
    }
    overrides.update(params_overrides or {})
    params = PoseParams.from_user_config(overrides)
    detector = SimpleNamespace(
        model=lambda frames, **kw: [_fake_result() for _ in frames],
        batch_size=4,
        imgsz=64,
        conf_threshold=0.5,
        check_person=lambda result: (
            True,
            result.orig_img,
            0.5,
            np.array([80, 60, 240, 220], dtype=float),
            result.keypoints.data.cpu().numpy()[0] if result.keypoints else None,
        ),
    )
    processor = vp.VideoProcessor(
        detector, params, media_root=str(tmp_path), report_dir=str(tmp_path / "reports")
    )
    processor._clip_filter = fake_filter
    return processor


@pytest.fixture(scope="module")
def sample_video(tmp_path_factory):
    return _make_video(tmp_path_factory.mktemp("videos"), frames=180, fps=30)


class TestClipGate:
    def test_disabled_keeps_legacy_behavior(self, sample_video, tmp_path):
        """闸门关闭时返回 disabled 判定，切割照常发生。"""
        processor = _build_processor(tmp_path, clip_enabled=False, fake_filter=None)
        ret = processor.process_video_file(sample_video)
        verdict = ret[7]
        assert verdict["verdict"] == "disabled"
        assert ret[4] >= 1  # clips
        assert os.path.exists(sample_video)  # delete_original_video=False

    def test_reject_skips_clipping_entirely(self, sample_video, tmp_path):
        """判定 reject：不切割不合并（clips=0），原视频保留（delete=False）。"""
        fake = _FakeClipFilter([{"is_positive": False}] * 6)
        processor = _build_processor(
            tmp_path, clip_enabled=True, fake_filter=fake,
            params_overrides={"clip_sample_seconds": 1.0},
        )
        ret = processor.process_video_file(sample_video)
        verdict = ret[7]
        assert verdict["verdict"] == "reject"
        assert ret[4] == 0  # clips
        assert os.path.exists(sample_video)

    def test_pass_clips_normally(self, sample_video, tmp_path):
        fake = _FakeClipFilter([{"is_positive": True}, {"is_positive": True}])
        processor = _build_processor(
            tmp_path, clip_enabled=True, fake_filter=fake,
            params_overrides={"clip_sample_seconds": 1.0},
        )
        ret = processor.process_video_file(sample_video)
        assert ret[7]["verdict"] == "pass"
        assert ret[4] >= 1  # clips

    def test_sample_interval_limits_classifications(self, sample_video, tmp_path):
        """clip_sample_seconds 节流：6 秒视频、30s 间隔只应分类 1 帧。"""
        fake = _FakeClipFilter([])
        processor = _build_processor(
            tmp_path, clip_enabled=True, fake_filter=fake,
            params_overrides={"clip_sample_seconds": 30.0},
        )
        processor.process_video_file(sample_video)
        assert len(fake.calls) == 1

    def test_report_written_with_crops(self, sample_video, tmp_path):
        fake = _FakeClipFilter([{"is_positive": True}, {"is_positive": False}])
        reports = tmp_path / "reports"
        processor = _build_processor(
            tmp_path, clip_enabled=True, fake_filter=fake,
            params_overrides={"clip_sample_seconds": 1.0},
        )
        assert processor._report is not None
        processor.process_video_file(sample_video)
        entries = list(reports.glob("*/report.json"))
        assert len(entries) == 1
        import json

        with open(entries[0], encoding="utf-8") as f:
            report = json.load(f)
        assert report["verdict"]["classified"] == 6
        assert len(report["frames"]) == 6
        html_path = entries[0].parent / "report.html"
        assert html_path.exists()


@pytest.fixture
def source(sample_video, tmp_path):
    return shutil.copy(sample_video, tmp_path / "source.mp4")


@pytest.mark.parametrize("error", ["weights_missing", "bad graph", "exception"])
def test_clip_load(source, tmp_path, monkeypatch, error):
    class Filter:
        load_error = error
        cache_dir = str(tmp_path)

        def __init__(self, **kwargs):
            assert kwargs["model_name"] == "ViT-B-32-quickgelu"
            assert kwargs["inference_threads"] == 2

        def load(self):
            if error == "exception":
                raise RuntimeError("bad graph")
            return False

    monkeypatch.setattr(vp, "ClipFilter", Filter)
    processor = _build_processor(tmp_path, True, None, {"delete_original_video": True})
    if error == "weights_missing":
        result = processor.process_video_file(str(source))
        assert result[7]["verdict"] == "insufficient"
        assert result[4] == 1
        assert "CLIP" in processor.clip_warning
        assert not source.exists()
    else:
        with pytest.raises(RuntimeError, match="bad graph"):
            processor.process_video_file(str(source))
        assert source.exists()


@pytest.mark.parametrize("failure", ["none", "exception"])
def test_classify_failure_after_rejection_keeps_original(source, tmp_path, failure):
    class Broken:
        calls = 0

        def classify(self, crop):
            self.calls += 1
            if self.calls == 1:
                return {"pos_prob": 0.1, "is_positive": False}
            if failure == "exception":
                raise RuntimeError("boom")
            return None

    processor = _build_processor(tmp_path, True, Broken(), {
        "clip_sample_seconds": 1.0, "delete_original_video": True,
    })
    with pytest.raises(RuntimeError, match="CLIP"):
        processor.process_video_file(str(source))
    assert source.exists()


@pytest.mark.parametrize("failure", ["missing", "short", "extra", "exception"])
def test_inference_failure_keeps_original(source, tmp_path, failure):
    processor = _build_processor(tmp_path, False, None, {"delete_original_video": True})
    model = processor.detector.model

    def infer(frames, **kwargs):
        if len(frames) == 4:  # 第一批成功，第二批故障
            return model(frames)
        if failure == "exception":
            raise RuntimeError("infer boom")
        return model(frames[:-1] if failure == "short" else frames + frames[:1])

    processor.detector.model = None if failure == "missing" else infer
    with pytest.raises(RuntimeError, match="模型|infer boom"):
        processor.process_video_file(str(source))
    assert source.exists()


def test_mid_video_frame_extraction_failure_keeps_original(source, tmp_path, monkeypatch):
    processor = _build_processor(tmp_path, False, None, {
        "decode_backend": "pyav", "delete_original_video": True,
    })
    grab = vp._av_grab_frame
    monkeypatch.setattr(vp, "_av_grab_frame", lambda ctx, t: None if t == 4 else grab(ctx, t))
    with pytest.raises(RuntimeError, match="抽帧"):
        processor.process_video_file(str(source))
    assert source.exists()


def test_pyav_seek_past_end_is_normal(sample_video):
    with vp.av.open(sample_video) as container:
        assert vp._av_grab_frame((container, container.streams.video[0]), 6.0) is None

    def seek(*args, **kwargs):
        raise EOFError("seek out of range")

    ctx = SimpleNamespace(seek=seek), SimpleNamespace(time_base=0.001, duration=6000)
    assert vp._av_grab_frame(ctx, 6.1) is None
    with pytest.raises(EOFError):
        vp._av_grab_frame(ctx, 0.5)
    ctx[1].duration = None
    ctx[0].duration = 6_000_000
    assert vp._av_grab_frame(ctx, 6.1) is None


def test_opencv_mid_video_read_failure_keeps_original(source, tmp_path, monkeypatch):
    processor = _build_processor(tmp_path, False, None, {
        "decode_backend": "opencv", "delete_original_video": True,
    })
    cap = vp.cv2.VideoCapture(str(source))
    monkeypatch.setattr(vp.cv2, "VideoCapture", lambda path: SimpleNamespace(
        isOpened=cap.isOpened, get=cap.get, set=cap.set, release=cap.release,
        read=lambda: (False, None) if cap.get(vp.cv2.CAP_PROP_POS_FRAMES) == 120 else cap.read(),
    ))
    with pytest.raises(RuntimeError, match="抽帧"):
        processor.process_video_file(str(source))
    assert not cap.isOpened()
    assert source.exists()
