"""识别完成后「删不删原视频」的分档规则。

2026-11 复盘：`process_video_file` 里 `if self.delete_original_video: safe_remove_file(video_path)`
曾是无条件的，而全片无正例 / CLIP 整段拒绝 / 用户中途停止都会让 `clip_paths` 为空——11 月的
录制分析里就有 59 条这样被清零（最大的 2.3GB / 2.4 小时）。

2026-12-06 定版规则（`delete_original_video` 打开时）：
- 切出了片段 → 删（产物就是这段录制的意义）；
- **整段看完一个人物区间都没有**（`check_person` 全未命中，如坐着打游戏/聊天）→ **也删**，
  这类录制开着人体识别没有任何用处（「辣椒爱健身小号」2026-12-05 五个文件 1.9GB 即此类）；
- 用户中途停止 / 根本读不出帧（检测器没真正扫过）→ 留；
- 命中了人但没切出片段（CLIP 整段拒绝 / 区间都太短 / `clip_video` 失败）→ 留。
"""
from app.core.pose.pose_params import PoseParams
from app.core.pose.video_processor import VideoProcessor


class _Detector:
    """只需要 `.model` 属性（真检测被 process_video 替身绕过）。"""

    model = None
    batch_size = 16


def make_processor(tmp_path, **overrides):
    params = PoseParams(**overrides) if overrides else PoseParams()
    params.delete_original_video = True
    return VideoProcessor(detector=_Detector(), params=params, media_root=str(tmp_path))


def fake_run(processor, *, person_segments=(), merged_segments=(), clip_paths=(), saved=100):
    """把「检测 + 切割」两步替换成固定结果，只留被删/保留的判断逻辑。"""
    processor.process_video = lambda *a, **kw: (
        100,
        saved,
        list(person_segments),
        [],
        [],
    )
    processor.merge_segments = lambda *a, **kw: list(merged_segments)
    processor.clip_video = lambda *a, **kw: list(clip_paths)


def test_no_person_deletes_original(tmp_path):
    """全片 check_person 未命中（一个人物区间都没有）→ 直接删，白占盘没意义。"""
    video = tmp_path / "坐着打游戏_000.mp4"
    video.write_bytes(b"x" * 2048)
    processor = make_processor(tmp_path)
    fake_run(processor)

    result = processor.process_video_file(str(video))

    assert not video.exists(), "整段没检测到人时原视频应该删掉"
    assert result[2] == 0        # 原始区间数
    assert result[6] == 2048     # deleted_bytes = 原视频大小


def test_user_stop_keeps_original(tmp_path):
    """用户中途停止：采样不完整，判不出有没有人，不能删。"""
    video = tmp_path / "stopped.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path)
    fake_run(processor)

    processor.process_video_file(str(video), stop_check=lambda: True)

    assert video.exists(), "停止请求下的不完整判定不能当「没人」把录制删掉"


def test_unreadable_video_keeps_original(tmp_path):
    """读不出帧（saved=0）= 检测器根本没扫过这段，不能按「没人」删。"""
    video = tmp_path / "broken.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path)
    fake_run(processor, saved=0)

    processor.process_video_file(str(video))

    assert video.exists()


def test_clip_filter_rejected_keeps_original(tmp_path):
    """命中了人但 CLIP 整段拒绝 → clip_paths 为空，属于「过滤」不是「没人」，保留。"""
    video = tmp_path / "clip_reject.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path)
    fake_run(
        processor,
        person_segments=[{"start": 0.0, "end": 10.0}],
        merged_segments=[{"start": 0.0, "end": 10.0}],
    )

    processor.process_video_file(str(video))

    assert video.exists()


def test_short_segments_keeps_original(tmp_path):
    """命中了人但区间都短于 min_segment_seconds（合并后为空）→ 保留。"""
    video = tmp_path / "too_short.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path)
    fake_run(processor, person_segments=[{"start": 0.0, "end": 3.0}])

    processor.process_video_file(str(video))

    assert video.exists()


def test_with_clips_deletes_original(tmp_path):
    """正常情况：切出了片段，原视频按开关删掉（不改变既有行为）。"""
    video = tmp_path / "normal.mp4"
    video.write_bytes(b"x" * 1024)
    clip = tmp_path / "normal_merged.mp4"
    processor = make_processor(tmp_path)
    fake_run(
        processor,
        person_segments=[{"start": 0.0, "end": 10.0}],
        merged_segments=[{"start": 0.0, "end": 10.0}],
        clip_paths=[str(clip)],
    )
    clip.write_bytes(b"y" * 512)

    result = processor.process_video_file(str(video))

    assert not video.exists()
    assert result[5] > 0        # output_bytes
    assert result[6] == 1024    # deleted_bytes = 原视频大小