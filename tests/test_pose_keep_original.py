"""识别完成后「删不删原视频」的分档规则。

2026-11 复盘：`process_video_file` 里 `if self.delete_original_video: safe_remove_file(video_path)`
曾是无条件的，而全片无正例 / CLIP 整段拒绝 / 用户中途停止都会让 `clip_paths` 为空——11 月的
录制分析里就有 59 条这样被清零（最大的 2.3GB / 2.4 小时）。

2026-12-10 定版规则（`delete_original_video` 打开时）：**跑完没产出任何片段就删**。
- 切出了片段 → 删（产物就是这段录制的意义）；
- 整段一个人物区间都没有（坐着打游戏/聊天、镜头里没人）→ 删；
- 命中了人但区间都短于 `min_segment_seconds` / CLIP 整段拒绝 → **也删**：跑完一轮什么都不剩，
  留着白占盘（2026-12-10「臀线比发际线高」30 分钟 404MB 就是这种：只捞到两个 9.96 秒区间）；
- 例外只有两种，都是「没判定成」而不是「判定为空」：用户中途停止、读不出帧（`saved=0`）；
- 唯一不删的产物为空情形：`clip_video` ffmpeg 报错（故障，删了就真没了）。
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


def test_clip_filter_rejected_deletes_original(tmp_path):
    """命中了人但 CLIP 整段拒绝 → 没产出片段，按规则删（跑完什么都不剩）。"""
    video = tmp_path / "clip_reject.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path, clip_filter_enabled=True)
    fake_run(
        processor,
        person_segments=[{"start": 0.0, "end": 40.0}],
        merged_segments=[{"start": 0.0, "end": 40.0}],
    )

    processor.process_video_file(str(video))

    assert not video.exists(), "整段被 CLIP 拒绝、没有产物时不该继续占盘"


def test_short_segments_deletes_original(tmp_path):
    """命中了人但区间都短于 min_segment_seconds（合并后为空）→ 删。"""
    video = tmp_path / "too_short.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path)
    fake_run(processor, person_segments=[{"start": 0.0, "end": 3.0}])

    processor.process_video_file(str(video))

    assert not video.exists()


def test_clip_failure_keeps_original(tmp_path):
    """ffmpeg 切割失败是故障不是结论：产物为空也必须留住原片。"""
    video = tmp_path / "clip_broken.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path)
    fake_run(
        processor,
        person_segments=[{"start": 0.0, "end": 40.0}],
        merged_segments=[{"start": 0.0, "end": 40.0}],
    )

    def boom(*a, **kw):
        processor._clip_failed = True   # clip_video 里 ffmpeg 报错时置的标记
        return []

    processor.clip_video = boom
    processor.process_video_file(str(video))

    assert video.exists(), "切割失败不能当成「没东西可留」把录制删掉"


def test_keep_flag_keeps_empty_result(tmp_path):
    """`keep_original_when_empty` 打开时，没切出片段也保留（默认是删）。"""
    video = tmp_path / "keep_empty.mp4"
    video.write_bytes(b"x" * 1024)
    processor = make_processor(tmp_path, keep_original_when_empty=True)
    fake_run(processor, person_segments=[{"start": 0.0, "end": 3.0}])

    processor.process_video_file(str(video))

    assert video.exists(), "开了保留开关就不该删"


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

def test_params_read_keep_flag_from_config():
    """设置页开关走 pose_detection.keep_original_when_empty，默认关（= 删）。"""
    assert PoseParams.from_user_config({}).keep_original_when_empty is False
    assert PoseParams.from_user_config({"keep_original_when_empty": True}).keep_original_when_empty is True
