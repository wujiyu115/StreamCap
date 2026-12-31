import { api } from "./client"
import type { AnalyticsOverview, Recording, RecordingStatusesResponse, ValidityCheckResponse } from "./types"

export const analyticsApi = {
    overview: (days: number) => api.get<AnalyticsOverview>(`/analytics/overview?days=${days}`),
}

export const recordingsApi = {
    list: () => api.get<{ recordings: Recording[] }>("/recordings"),
    statuses: () => api.get<RecordingStatusesResponse>("/recordings/statuses"),
    create: (body: Partial<Recording>) => api.post<Recording>("/recordings", body),
    createBatch: (lines: string[]) =>
        api.post<{ created: number; recordings: Recording[] }>("/recordings/batch", { lines }),
    update: (recId: string, body: Partial<Recording>) => api.put<Recording>(`/recordings/${recId}`, body),
    remove: (recId: string) => api.del<{ ok: boolean }>(`/recordings/${recId}`),
    batchDelete: (ids: string[]) =>
        api.post<{ deleted: number; not_found: string[] }>("/recordings/batch-delete", { ids }),
    setMonitor: (recId: string, enabled: boolean) =>
        api.post<Recording>(`/recordings/${recId}/monitor`, { enabled }),
    batchMonitor: (ids: string[], enabled: boolean) =>
        api.post<{
            ok: boolean
            /** 真正生效的条数（find 不到 / 执行失败的都不算） */
            count: number
            requested: number
            missing: string[]
            failed: { id: string; error: string }[]
        }>("/recordings/batch-monitor", { ids, enabled }),
    stop: (recId: string) => api.post<Recording>(`/recordings/${recId}/stop`),
    /** 主播主页地址：抖音/B 站后端查一次并缓存，其它平台就是直播间地址（kind=room） */
    profileUrl: (recId: string) =>
        api.get<import("./types").StreamerProfileLink>(`/recordings/${recId}/profile-url`),
    validitySnapshot: () => api.get<ValidityCheckResponse>("/recordings/validity"),
    checkValidity: (
        body: { ids: string[]; force?: boolean; force_since?: number },
        signal?: AbortSignal,
    ) => api.post<ValidityCheckResponse>("/recordings/check-validity", body, signal),
}

export const authApi = {
    session: () =>
        api.get<{ login_required: boolean; authenticated: boolean; username: string | null }>("/auth/session"),
    login: (username: string, password: string) =>
        api.post<{ ok: boolean; username: string }>("/auth/login", { username, password }),
    logout: () => api.post<{ ok: boolean }>("/auth/logout"),
    changePassword: (oldPassword: string, newPassword: string) =>
        api.post<{ ok: boolean }>("/auth/password", {
            old_password: oldPassword,
            new_password: newPassword,
        }),
}

export const settingsApi = {
    get: () => api.get<import("./types").SettingsData>("/settings"),
    /** 只发用户改过的键（构造式稀疏）；version 用于乐观并发，不匹配后端返回 409 */
    update: (patch: Record<string, unknown>, version?: string) =>
        api.put<import("./types").SettingsWriteResult>("/settings", { patch, version }),
    /** 删掉一个覆盖项，让该键恢复跟随默认层。keyPath 支持点号路径 */
    resetKey: (keyPath: string, version?: string) =>
        api.del<import("./types").SettingsResetResult>(
            `/settings/keys/${keyPath}`,
            version ? { version } : {},
        ),
    getCookies: () => api.get<{ cookies: Record<string, string> }>("/settings/cookies"),
    updateCookies: (cookies: Record<string, string>) =>
        api.put<{ ok: boolean }>("/settings/cookies", { cookies }),
    getAccounts: () => api.get<{ accounts: Record<string, Record<string, string>> }>("/settings/accounts"),
    updateAccounts: (accounts: Record<string, Record<string, string>>) =>
        api.put<{ ok: boolean }>("/settings/accounts", { accounts }),
    storage: () => api.get<import("./types").StorageSettings>("/settings/storage"),
    updateStorage: (body: import("./types").StorageSettingsInput) =>
        api.put<import("./types").StorageSettings>("/settings/storage", body),
    /** 连接测试会做多次真实远端读写，给足 180s（默认 30s 不够） */
    testStorage: (body: import("./types").StorageSettingsInput) =>
        api.post<{ ok: true }>("/settings/storage/test", body, undefined, 180_000),
}

export const mediaApi = {
    tree: (path: string) =>
        api.get<import("./types").MediaTreeResponse>(
            `/media/tree${path ? `?path=${encodeURIComponent(path)}` : ""}`,
        ),
    stats: (path = "") =>
        api.get<import("./types").MediaStats>(
            `/media/stats${path ? `?path=${encodeURIComponent(path)}` : ""}`,
        ),
    streamUrl: (relPath: string) => `/api/media/stream?path=${encodeURIComponent(relPath)}`,
    remove: (relPath: string) =>
        api.del<{ ok: boolean }>("/media", { path: relPath }),
    batchDelete: (paths: string[]) =>
        api.post<{ deleted: number; failed: string[] }>("/media/batch-delete", { paths }),
    clean: (path: string, maxBytes: number) =>
        api.post<{ deleted_files: number; deleted_dirs: number; skipped_products: number }>(
            "/media/clean",
            { path, max_bytes: maxBytes },
        ),
    liveUploads: () => api.get<import("./types").LiveUpload>("/media/live-uploads"),
    liveUploadAction: (action: "start" | "pause" | "resume") =>
        api.post<{ ok: true }>(`/media/live-uploads/${action}`),
}

export const systemApi = {
    info: () => api.get<import("./types").SystemInfo>("/system/info"),
    stats: () => api.get<import("./types").SystemStats>("/system/stats"),
    checkUpdate: () => api.post<Record<string, unknown>>("/system/check-update"),
}

export const douyinApi = {
    collections: (offset: number, limit: number) =>
        api.get<import("./types").DouyinCollections>(`/douyin/collections?offset=${offset}&limit=${limit}`),
    collectionSchedule: (body: { enabled: boolean; interval_minutes: number }) =>
        api.put<{ ok: true }>("/douyin/collections/schedule", body),
    collectionAction: (action: import("./types").CollectionMode | "pause" | "resume") =>
        api.post<{ ok: true }>(`/douyin/collections/${action}`),
    collectionUploadAction: (action: "enable" | "pause" | "resume") =>
        api.post<{ ok: true }>(`/douyin/collections/upload/${action}`),
    /** 抖音关注列表（我关注的人 / 谁在直播）。refresh 绕过服务端缓存重新拉。 */
    self: (refresh = false) =>
        api.get<import("./types").DouyinSelfProfile>(`/douyin/following/self${refresh ? "?refresh=true" : ""}`),
    following: (page = 1, pageSize = 20, refresh = false, query = "") =>
        api.get<import("./types").DouyinFollowingPage>(
            `/douyin/following?page=${page}&page_size=${pageSize}${refresh ? "&refresh=true" : ""}` +
                (query ? `&q=${encodeURIComponent(query)}` : ""),
        ),
    followingLive: (refresh = false) =>
        api.get<import("./types").DouyinLiveResponse>(
            `/douyin/following/live${refresh ? "?refresh=true" : ""}`,
        ),
    // 推荐直播（首页「换一批」那批）；没配 Cookie 也能读（平台给热门榜）
    recommendLive: (refresh = false) =>
        api.get<import("./types").DouyinRecommendFeed>(
            `/douyin/live/recommend${refresh ? "?refresh=true" : ""}`,
        ),
    liveStream: (webRid: string, quality?: string, refresh = false) =>
        api.get<import("./types").DouyinLiveStream>(
            `/douyin/live/stream?web_rid=${encodeURIComponent(webRid)}` +
                `${quality ? `&quality=${encodeURIComponent(quality)}` : ""}${refresh ? "&refresh=true" : ""}`,
        ),
    // 真取关：走创作者后台（后端用持久 profile 的浏览器发请求 + 回读校验）
    unfollow: (user: { sec_uid: string; nickname?: string; avatar?: string }) =>
        api.post<import("./types").DouyinUnfollowResult>("/douyin/following/unfollow", {
            sec_uid: user.sec_uid,
            nickname: user.nickname ?? "",
            avatar: user.avatar ?? "",
        }),
    // 关注：走创作者后台那个常驻浏览器，打开对方主页点自己的关注按钮 + 回读校验
    follow: (user: { sec_uid: string; nickname?: string }) =>
        api.post<import("./types").DouyinFollowResult>("/douyin/following/follow", {
            sec_uid: user.sec_uid,
            nickname: user.nickname ?? "",
        }),
    // Cookie 寿命（本地解析 sid_guard）：设置页/关注页用来提前提醒续期
    cookieStatus: () => api.get<import("./types").DouyinCookieStatus>("/douyin/cookie"),
    // 扫码登录：start 幂等（已在跑就返回当前状态），status 轮询到 confirmed 时后端顺手把 Cookie 写进设置
    loginStart: () => api.post<import("./types").DouyinLoginState>("/douyin/login"),
    loginStatus: () => api.get<import("./types").DouyinLoginState>("/douyin/login"),
    loginCancel: () => api.del<import("./types").DouyinLoginState>("/douyin/login"),
}

export const bilibiliApi = {
    loginStart: () => api.post<import("./types").BilibiliLoginState>("/bilibili/login"),
    loginStatus: () => api.get<import("./types").BilibiliLoginState>("/bilibili/login"),
    loginCancel: () => api.del<import("./types").BilibiliLoginState>("/bilibili/login"),
}

export const uploadsApi = {
    list: (page = 1, perPage = 15, provider?: string) =>
        api.get<import("./types").UploadsResponse>(
            `/uploads?page=${page}&per_page=${perPage}${provider ? `&provider=${encodeURIComponent(provider)}` : ""}`,
        ),
    retry: (jobId: string) => api.post<{ ok: boolean }>(`/uploads/${jobId}/retry`),
    /** 暂停排队中的任务（正在上传的会被后端 409 拒掉） */
    pause: (jobId: string) => api.post<{ ok: boolean }>(`/uploads/${jobId}/pause`),
    resumeJob: (jobId: string) => api.post<{ ok: boolean }>(`/uploads/${jobId}/resume`),
    /** 只删队列记录，不动磁盘视频 */
    removeJob: (jobId: string) => api.del<{ ok: boolean }>(`/uploads/${jobId}`),
    resumeChannel: (provider: string) =>
        api.post<{ ok: boolean }>(`/uploads/channels/${provider}/resume`),
    /** 手动暂停整条渠道：不再领新任务，正在上传的那单跑完为止 */
    pauseChannel: (provider: string) =>
        api.post<{ ok: boolean }>(`/uploads/channels/${provider}/pause`),
    channels: () => api.get<{ channels: import("./types").UploadChannel[] }>("/uploads/channels"),
    enqueue: (paths: string[], providers: string[]) =>
        api.post<import("./types").UploadEnqueueResponse>("/uploads/enqueue", { paths, providers }),
}

export const poseApi = {
    submit: (paths: string[], trigger = "manual", overrides?: Record<string, unknown>) =>
        api.post<{ task_id: string | null; status: string }>("/pose/tasks", {
            paths,
            trigger,
            overrides: overrides ?? null,
        }),
    list: () => api.get<{ tasks: import("./types").PoseTaskState[] }>("/pose/tasks"),
    stop: (taskId: string) => api.post<import("./types").PoseTaskState>(`/pose/tasks/${taskId}/stop`),
    log: (taskId: string, offset = 0) =>
        api.get<{ chunk: string; next_offset: number }>(
            `/pose/tasks/${taskId}/log?offset=${offset}`,
        ),
}
