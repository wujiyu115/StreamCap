import hashlib

import httpx
import pytest

from app.core.pose import clip_weights
from app.core.pose.pose_params import DEFAULT_DETECTION_MODEL, DEFAULT_POSE_MODEL, PoseParams
from scripts import download_clip_model


def test_bundled_model_paths_upgrade_only_known_pt_files(tmp_path):
    legacy = {"model_path": DEFAULT_DETECTION_MODEL[:-5] + ".pt", "pose_model_path": DEFAULT_POSE_MODEL[:-5] + ".pt"}
    upgraded = PoseParams.from_user_config(legacy)
    assert upgraded.model_path == DEFAULT_DETECTION_MODEL
    assert upgraded.pose_model_path == DEFAULT_POSE_MODEL
    custom = str(tmp_path / "yolov8n.onnx")
    assert PoseParams.from_user_config({"model_path": custom}).model_path == custom


def test_clip_download_checks_content_and_reuses_it(tmp_path, monkeypatch):
    data = b"sample weights"
    target = tmp_path / clip_weights.CLIP_FILE
    target.write_bytes(b"old")
    calls = []

    def respond(request):
        calls.append(request)
        assert clip_weights.CLIP_REVISION in request.url.path
        return httpx.Response(200, content=b"incomplete" if len(calls) == 1 else data)

    monkeypatch.setattr(download_clip_model, "CLIP_SIZE", len(data))
    monkeypatch.setattr(download_clip_model, "CLIP_SHA256", hashlib.sha256(data).hexdigest())
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(download_clip_model.httpx, "stream", client.stream)
        with pytest.raises(ValueError, match="校验失败"):
            download_clip_model.download(tmp_path)
        assert target.read_bytes() == b"old"
        assert list(tmp_path.iterdir()) == [target]
        assert download_clip_model.download(tmp_path) == target
        assert target.read_bytes() == data
        assert download_clip_model.download(tmp_path) == target
        assert len(calls) == 2
