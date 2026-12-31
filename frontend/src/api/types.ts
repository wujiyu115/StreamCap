/** 主播主页跳转地址：kind=profile 才是主页，room 表示该平台房间页即主页 / 解析失败兜底 */
export interface StreamerProfileLink {
    url: string
    kind: "profile" | "room"
    cached: boolean
    reason: string | null
    platform_key: string | null
}

export interface Recording {
    rec_id: string
    url: string
    streamer_name: string
    record_format: string
    quality: string
    segment_record: boolean
    segment_time: number | string
    monitor_status: boolean
    scheduled_recording: boolean
    scheduled_start_time: string | null
    monitor_hours: string | null
    recording_dir: string | null
    media_path: string | null
    enabled_message_push: boolean
    only_notify_no_record: boolean
    special_attention: boolean
    flv_use_direct_download: boolean
    video_bitrate: number | null
    pose_enabled: boolean | null
    platform: string | null
    platform_key: string | null
    title: string
    display_title: string
    live_title: string | null
    status_info: string | null
    is_live: boolean
    is_recording: boolean
    is_checking: boolean
    manually_stopped: boolean
    stopping_in_progress: boolean
    speed: string
    start_time: string | null
    cumulative_duration_seconds: number
    last_duration_seconds: number
    scheduled_time_range: string[] | null
    record_url: string | null
    current_output_file: string | null
    state: "recording" | "error" | "live" | "offline" | "stopped" | "checking" | "unknown"
    unsupported?: boolean
    consecutive_failures?: number
    created_at?: number | null
    last_live_time?: number | null
    live_count?: number
    avg_live_interval?: number | null
}

export interface RecordingStatusSnapshot {
    rec_id: string
    state: Recording["state"]
    status_info: string | null
    is_recording: boolean
    is_live: boolean
    is_checking: boolean
    monitor_status: boolean
    speed: string
    live_title: string | null
    start_time: string | null
    cumulative_duration_seconds: number
    last_duration_seconds: number
}

export interface RecordingStatusesResponse {
    recordings: RecordingStatusSnapshot[]
    recording_enabled: boolean
    server_time: string
}

export interface ValidityCheckResult {
    rec_id: string
    streamer_name: string
    url: string
    platform: string | null
    platform_key: string | null
    status: "live" | "offline" | "invalid" | "error"
    anchor_name: string | null
    title: string | null
    detail: string | null
    precise: boolean
    checked_at?: number
    cached?: boolean
}

export interface ValidityCheckResponse {
    results: ValidityCheckResult[]
    not_found: string[]
    pending: number
}

export type FailureReason = "transient" | "repeated" | "unsupported" | "invalid"

export type FailureReasonCounts = Record<FailureReason, number>

export interface AnalyticsOverview {
    days: number
    summary: {
        sessions: number
        seconds: number
        files: number
        bytes: number
        active_anchors: number
        monitoring: number
        checks: number
        check_failures: number
        sessions_prev: number
        sessions_change_pct: number | null
        starts: number
        aborts: number
        notify_only: number
        recordable_sessions: number
        record_coverage: number | null
        abort_rate: number | null
    }
    trend: { date: string; sessions: number; seconds: number; files: number; bytes: number }[]
    rankings: {
        top_sessions: { rec_id: string; name: string; sessions: number; seconds: number; files: number; bytes: number }[]
        top_single_day: { rec_id: string; name: string; date: string; seconds: number }[]
        top_frequency: { rec_id: string; name: string; live_count: number; avg_interval_hours: number | null }[]
        top_bytes: {
            rec_id: string
            name: string
            bytes: number
            files: number
            seconds: number
            bytes_per_hour: number | null
        }[]
        top_failures: { rec_id: string; name: string; checks: number; failures: number; failure_rate: number | null }[]
    }
    idle: { rec_id: string; name: string; idle_days: number; days_left: number | null }[]
    never_recorded: { rec_id: string; name: string }[]
    auto_stopped: {
        rec_id: string
        name: string
        stopped_at: number
        reason: string | null
        re_enabled: boolean
    }[]
    histogram: number[]
    streamer_hours: { rec_id: string; name: string; hours: number[]; total: number; peak_hour: number }[]
    platform_checks: {
        platform: string
        checks: number
        failures: number
        failure_rate: number
        reasons: FailureReasonCounts
    }[]
    failure_reasons: FailureReasonCounts
    pose: { output_bytes: number; deleted_bytes: number }
    disk: {
        path: string
        total_bytes: number | null
        used_bytes: number | null
        free_bytes: number | null
        recordings_bytes: number
        recordings_files: number
        recordings_video_files: number
        sampled_at: number | null
        cached: boolean
        bytes_per_day: number
        days_left_estimate: number | null
    }
    storage: { total_bytes: number; files: { name: string; bytes: number }[] }
}

export interface MediaItem {
    type: "folder" | "video" | "image"
    name: string
    rel_path: string
    count?: number
    ext?: string
    size?: string
    bytes?: number
    mtime: number
}

export interface MediaTreeResponse {
    path: string
    items: MediaItem[]
}

export interface MediaStats {
    total_files: number
    video_files: number
    total_bytes: number
    total_size: string
    protected_files?: string[]
}

export interface SystemStats {
    total_recordings: number
    active_recordings: number
    monitoring_recordings: number
    stopped_monitoring: number
    recording_enabled: boolean
    storage: MediaStats
}

export interface SystemInfo {
    version: string | null
    kernel_version: string | null
    release_date: string | null
    updates: Record<string, string[]> | null
    announcement: Record<string, Array<{ title: string; content: string }>> | null
    introduction: Record<string, string> | null
    open_source_license: string | null
}

export interface SettingsData {
    /** 有效配置：默认层 ⊕ 用户覆盖层，后端在内存里派生，不落盘 */
    user_settings: Record<string, unknown>
    /** 默认层（镜像内只读模板），用于展示「默认值」和判断是否已覆盖 */
    default_settings: Record<string, unknown>
    /** 稀疏覆盖层：只含用户显式改过的键，落盘的就是这份 */
    user_overrides: Record<string, unknown>
    /** 覆盖层指纹，写入时带回做乐观并发 */
    version: string
    language_code: string
}

export interface SettingsWriteResult {
    ok: boolean
    changed: boolean
    version: string
    user_overrides: Record<string, unknown>
}

export interface SettingsResetResult {
    ok: boolean
    removed: boolean
    /** 恢复默认后该键的有效值 */
    value: unknown
    version: string
    user_overrides: Record<string, unknown>
}

export interface StorageSettings {
    url: string
    username: string
    has_password: boolean
    /** 相对 WebDAV 根目录，不含 115: 前缀 */
    collection_dir: string
    live_dir: string
    verify: boolean
    delete_local: boolean
    version: string
}

/** PUT /api/settings/storage 与 POST /api/settings/storage/test 共用；password 为空表示保留已存密码 */
export interface StorageSettingsInput {
    url: string
    username: string
    password: string
    collection_dir: string
    live_dir: string
    verify: boolean
    delete_local: boolean
    version: string
}

export interface BilibiliLoginState {
    state: "idle" | "starting" | "waiting" | "scanned" | "confirmed" | "failed" | "cancelled" | "timeout"
    qrcode: string | null
    saved: boolean
    error?: string
}

export interface UploadJob {
    id: string
    source_task_id: string
    provider: string
    status: "pending" | "uploading" | "retrying" | "paused" | "completed" | "failed" | "blocked_auth"
    files: string[]
    title: string
    attempts: number
    next_attempt_at: number
    remote_id: string | null
    message: string
    created_at: string
    updated_at: string
}

export interface UploadChannel {
    provider: string
    enabled: boolean
    status: "active" | "blocked_auth" | "cooling" | "paused"
    message: string
    notified: number
    updated_at: string | null
    /** cooling 时的冷却到期 Unix 秒；0 表示没有冷却 */
    resume_at: number
    /** 连续限流次数，成功后归零 */
    cool_downs: number
    /** 该渠道两个投稿之间的最小间隔（秒），来自 uploads.min_interval_seconds（或渠道自己覆盖的值） */
    min_interval_seconds: number
    /** 渠道是否单独设了自己的间隔（false = 跟随全局节奏） */
    interval_overridden: boolean
    /** 该渠道一单能放几个文件（抖音不支持多 P，为 false） */
    supports_multi_parts: boolean
    /** 该渠道的任务总数 / 还没投完的数量（tab 徽标用） */
    total_jobs: number
    active_jobs: number
    /** 下一次能投递的 Unix 秒（冷却到期或节奏门窗口）；0 表示现在就能投 */
    next_slot_at: number
}

export interface UploadsResponse {
    jobs: UploadJob[]
    channels: UploadChannel[]
    total: number
    page: number
    per_page: number
    provider?: string | null
}

export interface UploadEnqueueResponse {
    files: number
    queued: number
    skipped_uploaded: number
    skipped_queued: number
    providers: string[]
    missing: string[]
}

export interface PoseTaskState {
    task_id: string | null
    task_dir: string | null
    status: "running" | "completed" | "failed" | "cancelled"
    state?: string
    pid?: number
    trigger?: string
    video_name?: string
    video_idx?: number
    total_videos?: number
    video_percent?: number
    total_percent?: number
    message?: string
    pending_files?: string[]
    summary?: {
        videos: number
        frames: number
        saved: number
        segments: number
        merged_segments: number
        clips: number
    }
    started_at?: string
    finished_at?: string
    queue_length?: number
    log_size?: number
}

export type CollectionMode = "full" | "incremental"

export interface CollectionUpload {
    state: "disabled" | "idle" | "uploading" | "paused" | "retrying"
    ready: boolean
    reason: "" | "manual" | "unavailable" | "transfer" | "verification" | "local" | "storage"
    attempts: number
    retry_at: number
    pending: number
    uploaded: number
    current: string
    bytes: number
    size: number
    stage: "" | "uploading" | "verifying" | "cleanup"
    queue: Array<{ id: string; title: string }>
    /** 旧后端无这些字段，按原默认值回退（抖音收藏 / 抖音直播，校验+清理本地） */
    remote_dir?: string
    verify?: boolean
    delete_local?: boolean
}

export interface LiveUpload extends Omit<CollectionUpload, "state" | "reason"> {
    state: Exclude<CollectionUpload["state"], "disabled"> | "scanning"
    reason: CollectionUpload["reason"] | "interrupted"
    skipped: number
}

export interface DouyinCollections {
    schedule: { enabled: boolean; interval_minutes: number; next_at: number }
    state: "idle" | "running" | "pausing" | "paused" | "completed"
    mode: CollectionMode
    reason: "" | "login_required" | "rate_limited" | "network" | "storage" | "invalid_response"
        | "interrupted" | "manual" | "account_changed" | "unavailable"
    pages: number
    scanned: number
    downloaded: number
    skipped: number
    failed: number
    current: string
    part: number
    parts: number
    bytes: number
    size: number
    total: number
    upload: CollectionUpload
    history: Array<{
        id: string
        title: string
        author: string
        kind: "video" | "images"
        files: number
        completed_at: number
        upload_status: "local" | "pending" | "uploading" | "uploaded" | "failed"
    }>
}

/** 抖音关注列表：账号信息 */
export interface DouyinSelfProfile {
    sec_uid: string
    uid: string
    nickname: string
    unique_id: string
    avatar: string
    follower_count: number | null
    following_count: number | null
    aweme_count: number | null
}

/** 抖音关注列表：关注的用户 */
export interface DouyinFollowingUser {
    sec_uid: string
    uid: string
    nickname: string
    unique_id: string
    short_id: string
    signature: string
    avatar: string
    follower_count: number | null
    following_count: number | null
    aweme_count: number | null
    verified: boolean
    custom_verify: string
    /** 关注列表里直接带在播房间时为房间号（老接口行为，可能为空） */
    room_id: string
}

export interface DouyinFollowingPage {
    users: DouyinFollowingUser[]
    page: number
    page_size: number
    /** 后面还有没有页 */
    has_more: boolean
    /** 抖音返回的关注总数（可能为 null） */
    total: number | null
    /** 搜索模式下命中的条数（非搜索为 null）；抖音没有搜索接口，是本地过滤出来的 */
    matched_total: number | null
    /** 本次生效的搜索词（服务端归一化后） */
    query: string
    /** 服务端已经取到的页数，用于「下一页」可用性判断 */
    max_page: number
    fetched_at: number
}

export interface DouyinLiveAnchor {
    sec_uid: string
    nickname: string
    avatar: string
    web_rid: string
}

export interface DouyinLiveRoom {
    web_rid: string
    room_id: string
    title: string
    cover: string
    online: string | null
    tag: string | null
    status: number | null
    anchor: DouyinLiveAnchor
    /**
     * 列表接口自带的签名直链（只有 h264 档位才会填，空串=得再走 `/douyin/live/stream`）。
     * 「关注在播」那批实测就是 h264 全画质，可以直接播，省一次取流请求。
     */
    play_url?: string
    /** "flv" / "hls" */
    playback?: string
    /** 清晰度叫法（原画/超清/…），与 DouyinLiveStream.quality 不同源 */
    quality?: string
    codec?: string
    /** 直链签名到期时间（秒级时间戳，0 = 未知） */
    expire_at?: number
}

export interface DouyinLiveResponse {
    rooms: DouyinLiveRoom[]
    fetched_at: number
}

/** 推荐直播：同一批房间结构与「关注在播」一致，前端共用卡片与播放器 */
export interface DouyinRecommendFeed {
    rooms: DouyinLiveRoom[]
    /** true = 按登录态个性化；false = 热门榜（没配 Cookie 或登录态失效时的自动降级） */
    personalized: boolean
    fetched_at: number
}

/** 直播间播放直链（抖音 CDN 签名地址，主盯重开会换 stream id） */
export interface DouyinLiveStream {
    web_rid: string
    is_live: boolean
    /** 播放器直接用的地址（已升成 https，避免 HTTPS 部署下的 mixed content） */
    play_url: string
    /** flv = mpegts.js 解封装；hls = Safari 原生/H.265 房间；空 = 拿不到地址 */
    playback: "flv" | "hls" | ""
    quality: string
    codec: string
    title: string
    anchor_name: string
    /** 抖音 CDN 签名的过期时刻（epoch 秒），0 表示地址没带 */
    expire_at: number
    fetched_at: number
}

/** 抖音 Cookie 登录态寿命（解析本地 sid_guard，不发出网请求） */
/** 取消关注结果：verified 为 true 才代表回读确认已取关（status_code 0 不算数） */
export interface DouyinFollowResult {
    ok: boolean
    nickname: string
    /** 回读主页按钮确认已关注；false 说明没确认到 */
    verified: boolean
}

export interface DouyinUnfollowResult {
    ok: boolean
    nickname: string
    verified: boolean
}

export interface DouyinCookieStatus {
    has_cookie: boolean
    /** missing 没配 / unknown 读不到寿命 / expired 已过期 / expiring 快到期 / ok 还早 */
    state: "missing" | "unknown" | "ok" | "expiring" | "expired"
    /** epoch 秒，null = 读不到 */
    expires_at: number | null
    issued_at: number | null
    ttl_seconds: number | null
    days_left: number | null
}

/** 扫码登录会话状态：idle = 还没开始；其余与后端 DouyinLoginSession 一致 */
export type DouyinLoginStateName =
    | "idle"
    | "starting"
    | "waiting"
    | "confirming"
    | "verify"
    | "confirmed"
    | "failed"
    | "cancelled"
    | "timeout"

/** 扫码登录轮询快照（``error`` 是 ``err.xxx|附加信息``，走 translateError 翻） */
export interface DouyinLoginState {
    state: DouyinLoginStateName
    /** data:image/png;base64 的二维码，前端直接塞 <img src> */
    qrcode?: string
    /** 抖音页面自己的提示文案（不翻译） */
    hint?: string
    /** 需要额外安全验证（换了一张验证码） */
    verify?: boolean
    /** 本部署没装浏览器组件（playwright），只能手动粘贴 Cookie */
    unavailable?: boolean
    /** 首页没给登录入口（改版/风控/首屏太慢），浏览器本身可用——重试或手动填 Cookie */
    page_blocked?: boolean
    /** Cookie 已经写进设置了 */
    saved?: boolean
    /** 失败原因码，形如 ``err.douyinLoginFailed|RuntimeError: boom`` */
    error?: string
    /** 二维码剩余有效秒数 */
    expires_in?: number
}
