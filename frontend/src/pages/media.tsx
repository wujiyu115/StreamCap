import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
    ArrowLeft,
    ArrowDownUp,
    ArrowDownNarrowWide,
    Eraser,
    ChevronRight,
    FileVideo,
    Folder,
    FolderOpen,
    LayoutGrid,
    List,
    Loader2,
    Play,
    RefreshCw,
    Sparkles,
    Trash2,
    UploadCloud,
} from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { mediaApi, poseApi, uploadsApi } from "@/api"
import type { MediaItem } from "@/api/types"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
    Dialog,
    DialogContent,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { formatTimestamp } from "@/components/status"
import { PlayerDialog } from "@/components/player-dialog"
import { LiveUploadDialog } from "@/components/live-upload-dialog"
import { PoseTaskPanel } from "@/components/pose-task-panel"
import { useVideoMeta } from "@/hooks/use-video-meta"
import { useI18n , translateError } from "@/i18n"
import { useConfirm } from "@/components/confirm-dialog"
import { toast } from "@/lib/toast"
import { useSearchParams } from "react-router-dom"

export default function MediaPage() {
    const { t, tf } = useI18n()
    const confirmBox = useConfirm()
    const queryClient = useQueryClient()
    // 录制管理「打开目录」跳转带 ?path=；导航内切换时同步更新 URL。
    // 切 tab 会卸载本页组件，目录与滚动位置持久化到 localStorage，挂载时恢复
    const [searchParams, setSearchParams] = useSearchParams()
    const [path, setPathState] = useState(
        () => searchParams.get("path") ?? localStorage.getItem("media-path") ?? "",
    )
    const pathRef = useRef(path)

    const setPath = (next: string) => {
        setPathState(next)
        localStorage.setItem("media-path", next)
        setSearchParams(next ? { path: next } : {}, { replace: true })
    }
    const [selected, setSelected] = useState<Set<string>>(new Set())
    const [previewItem, setPreviewItem] = useState<MediaItem | null>(null)
    const [lastViewed, setLastViewed] = useState<string | null>(null)
    const [cleanOpen, setCleanOpen] = useState(false)
    // 批量上传：选中的文件/文件夹 → 选渠道 → 进自动上传队列（后端按文件×渠道去重跳过已上传）
    const [uploadOpen, setUploadOpen] = useState(false)
    const [uploadProviders, setUploadProviders] = useState<string[]>([])
    // 清理阈值持久化（原版 LS_THRESH 同款）：|| 兜底，空串/未存时回默认 10
    const [cleanMb, setCleanMb] = useState(() => localStorage.getItem("media-clean-mb") || "10")
    const [search, setSearch] = useState("")
    const [viewMode, setViewMode] = useState<"list" | "grid">(
        () => (localStorage.getItem("media-view") as "list" | "grid") || "list",
    )
    // 排序规则：字段（名称/修改时间/大小）+ 升降序，与 viewMode 同款 localStorage 持久化
    // 文件夹恒排文件前；名称用 localeCompare（中文友好），大小排序时文件夹用 count、文件用 bytes
    const [sortBy, setSortBy] = useState<"name" | "mtime" | "size">(
        () => (localStorage.getItem("media-sort-by") as "name" | "mtime" | "size") || "name",
    )
    // 仅显式存过 "0" 才降序，未设置/脏值都回落默认升序
    const [sortAsc, setSortAsc] = useState(() => localStorage.getItem("media-sort-asc") !== "0")

    // 各目录滚动位置记忆（Frostcast 同款）：离开时存，回来时恢复。
    // 滚动容器是本页文件区的独立滚动 div（class="list-scroll"）
    const scrollPos = useRef<Record<string, number>>({})
    const pendingRestore = useRef<number | null>(null)
    const getScroller = () => document.querySelector(".list-scroll") as HTMLElement | null

    const { data: tree, isLoading } = useQuery({
        queryKey: ["media-tree", path],
        queryFn: () => mediaApi.tree(path),
    })
    const { data: stats } = useQuery({
        queryKey: ["media-stats", path],
        queryFn: () => mediaApi.stats(path),
    })

    // 恢复持久化的滚动位置表，并把恢复出的目录同步进 URL（保持地址栏一致）
    useEffect(() => {
        try {
            scrollPos.current = JSON.parse(localStorage.getItem("media-scroll") ?? "{}") as Record<
                string,
                number
            >
        } catch {
            scrollPos.current = {}
        }
        pendingRestore.current = scrollPos.current[pathRef.current] ?? 0
        // 挂载路径（含 ?path= 跳转进入的）也记为「上次目录」，切 tab 回来回到这里
        localStorage.setItem("media-path", pathRef.current)
        if (pathRef.current && searchParams.get("path") !== pathRef.current) {
            setSearchParams({ path: pathRef.current }, { replace: true })
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    useEffect(() => {
        pathRef.current = path
    }, [path])

    // 实时记录当前目录滚动位置到内存表（卸载时统一持久化）。
    // 卸载时 passive cleanup 晚于 DOM 移除，读不到 scroller，所以不能在卸载时才读位置
    useEffect(() => {
        const scroller = getScroller()
        if (!scroller) return
        const onScroll = () => {
            scrollPos.current[pathRef.current] = scroller.scrollTop
        }
        scroller.addEventListener("scroll", onScroll, { passive: true })
        return () => {
            scroller.removeEventListener("scroll", onScroll)
            try {
                localStorage.setItem("media-scroll", JSON.stringify(scrollPos.current))
            } catch {
                // localStorage 满等异常时静默放弃
            }
        }
    }, [])

    useEffect(() => {
        if (pendingRestore.current != null) {
            const scroller = getScroller()
            if (scroller) scroller.scrollTop = pendingRestore.current
            pendingRestore.current = null
        }
    }, [tree])

    useEffect(() => {
        localStorage.setItem("media-view", viewMode)
    }, [viewMode])

    useEffect(() => {
        localStorage.setItem("media-sort-by", sortBy)
    }, [sortBy])

    useEffect(() => {
        localStorage.setItem("media-sort-asc", sortAsc ? "1" : "0")
    }, [sortAsc])

    useEffect(() => {
        localStorage.setItem("media-clean-mb", cleanMb)
    }, [cleanMb])

    const invalidate = () => {
        queryClient.invalidateQueries({ queryKey: ["media-tree"] })
        queryClient.invalidateQueries({ queryKey: ["media-stats"] })
    }

    const deleteMutation = useMutation({
        mutationFn: (rel: string) => mediaApi.remove(rel),
        onSuccess: () => {
            toast.success(t("common.success"))
            invalidate()
        },
        onError: (e: Error) => toast.error(translateError(e.message)),
    })

    const batchDeleteMutation = useMutation({
        mutationFn: (paths: string[]) => mediaApi.batchDelete(paths),
        onSuccess: (d) => {
            toast.success(tf("media.deleteSuccess", { count: d.deleted }))
            if (d.failed.length) toast.warning(tf("media.deleteFailedItems", { count: d.failed.length }))
            setSelected(new Set())
            invalidate()
        },
        onError: (e: Error) => toast.error(translateError(e.message)),
    })

    const cleanMutation = useMutation({
        mutationFn: () => mediaApi.clean(path, Math.round(parseFloat(cleanMb || "0") * 1024 * 1024)),
        onSuccess: (d) => {
            toast.success(
                tf("media.cleanResult", {
                    files: d.deleted_files,
                    dirs: d.deleted_dirs,
                    skipped: d.skipped_products,
                }),
            )
            setCleanOpen(false)
            invalidate()
        },
        onError: (e: Error) => toast.error(translateError(e.message)),
    })

    const allItems = tree?.items ?? []
    // 排序在搜索过滤之前做（搜索结果也按当前规则排序）
    const sortedItems = useMemo(() => {
        // 脏 localStorage 值（旧版本/手改）回落到默认名称排序，避免落进 size 分支
        const key: "name" | "mtime" | "size" =
            sortBy === "mtime" || sortBy === "size" ? sortBy : "name"
        const cmp = (a: MediaItem, b: MediaItem) => {
            let d = 0
            if (key === "name") {
                d = a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" })
            } else if (key === "mtime") {
                d = (a.mtime ?? 0) - (b.mtime ?? 0)
            } else {
                // 文件夹按条目数、文件按字节数
                d =
                    (a.type === "folder" ? (a.count ?? 0) : (a.bytes ?? 0)) -
                    (b.type === "folder" ? (b.count ?? 0) : (b.bytes ?? 0))
            }
            return sortAsc ? d : -d
        }
        const folders = allItems.filter((i) => i.type === "folder").sort(cmp)
        const media = allItems.filter((i) => i.type !== "folder").sort(cmp)
        return folders.concat(media)
    }, [allItems, sortBy, sortAsc])
    const items = useMemo(() => {
        const q = search.trim().toLowerCase()
        return q ? sortedItems.filter((it) => it.name.toLowerCase().includes(q)) : sortedItems
    }, [sortedItems, search])
    const protectedFiles = new Set((stats?.protected_files ?? []).map((p) => p))
    const segments = path ? path.split("/") : []

    // 预览队列：当前目录的媒体文件按显示顺序，供播放器上一个/下一个切换
    const previewQueue = useMemo(() => items.filter((i) => i.type !== "folder"), [items])
    // 按 rel_path 定位（原版 Frostcast 同款）：删除刷新后 tree 重建对象，
    // indexOf 按引用比对会失联（症状：删除一个后「上一个」永久禁用、下一个越界跳首项）
    const playIdx = previewItem
        ? previewQueue.findIndex((m) => m.rel_path === previewItem.rel_path)
        : -1
    // 原版 open() 同款：同时记「正在播放」与「最近查看」，上一个/下一个也走这里，列表高亮才跟手
    const play = (it: MediaItem) => {
        setPreviewItem(it)
        setLastViewed(it.rel_path)
    }

    const poseMutation = useMutation({
        mutationFn: (paths: string[]) => poseApi.submit(paths),
        onSuccess: () => {
            toast.success(t("pose.submitted"))
            queryClient.invalidateQueries({ queryKey: ["pose-tasks"] })
        },
        onError: (e: Error) => toast.error(translateError(e.message)),
    })

    const submitPose = async () => {
        // 文件夹也允许提交（后端递归展开为目录内全部视频）
        const targets = selectedTargets()
        if (targets.length === 0) return
        const ok = await confirmBox({
            description: tf("pose.submitConfirm", { count: targets.length }),
            confirmText: t("pose.submitConfirmAction"),
        })
        if (ok) {
            poseMutation.mutate(targets)
        }
    }

    const channelsQuery = useQuery({
        queryKey: ["upload-channels"],
        queryFn: () => uploadsApi.channels(),
        enabled: uploadOpen,
    })

    // 打开对话框时默认勾选已启用的渠道（用户已经改过选择就不覆盖）
    useEffect(() => {
        if (!uploadOpen || !channelsQuery.data) return
        const all = channelsQuery.data.channels
        setUploadProviders((prev) =>
            prev.length ? prev : all.filter((ch) => ch.enabled).map((ch) => ch.provider),
        )
    }, [uploadOpen, channelsQuery.data])

    const uploadMutation = useMutation({
        mutationFn: (vars: { paths: string[]; providers: string[] }) =>
            uploadsApi.enqueue(vars.paths, vars.providers),
        onSuccess: (res) => {
            if (res.queued > 0) {
                toast.success(
                    tf("media.uploadQueued", {
                        queued: res.queued,
                        uploaded: res.skipped_uploaded,
                        pending: res.skipped_queued,
                    }),
                )
            } else {
                toast.info(t("media.uploadAllSkipped"))
            }
            setUploadOpen(false)
            // 设置页的上传记录列表跟着刷新
            queryClient.invalidateQueries({ queryKey: ["uploads"] })
        },
        onError: (e: Error) => toast.error(translateError(e.message)),
    })

    // 与人体识别同一套目标筛选：文件夹也允许提交（后端递归展开成目录内全部视频）
    const selectedTargets = () =>
        Array.from(selected).filter((rel) => {
            const item = items.find((i) => i.rel_path === rel)
            return item && (item.type === "video" || item.type === "folder")
        })

    const submitUpload = () => {
        const targets = selectedTargets()
        if (targets.length === 0 || uploadProviders.length === 0) return
        uploadMutation.mutate({ paths: targets, providers: uploadProviders })
    }

    const navigate = (rel: string) => {
        // 离开前记录当前目录滚动位置（返回时恢复）
        const scroller = getScroller()
        if (scroller) scrollPos.current[path] = scroller.scrollTop
        pendingRestore.current = scrollPos.current[rel] ?? 0
        setPath(rel)
        setSelected(new Set())
        setSearch("")
        setLastViewed(null)
    }

    const toggleSelect = (rel: string) => {
        setSelected((prev) => {
            const next = new Set(prev)
            if (next.has(rel)) next.delete(rel)
            else next.add(rel)
            return next
        })
    }

    const selectableFiles = items.filter((i) => i.type !== "folder")
    const allSelected =
        selectableFiles.length > 0 && items.every((i) => i.type !== "folder" || selected.has(i.rel_path))

    const handleDelete = async (item: MediaItem) => {
        const ok = await confirmBox({
            description: tf("media.deleteFileConfirm", { name: item.name }),
            destructive: true,
        })
        if (ok) {
            deleteMutation.mutate(item.rel_path)
        }
    }

    const handleBatchDelete = async () => {
        if (selected.size === 0) return
        const ok = await confirmBox({
            description: tf("media.deleteBatchConfirm", { count: selected.size }),
            destructive: true,
        })
        if (ok) {
            batchDeleteMutation.mutate(Array.from(selected))
        }
    }

    // 页面满高布局：头部（统计+工具栏+面包屑）固定，仅文件区滚动
    return (
        <div className="flex min-h-0 flex-1 flex-col gap-4">
            <div className="shrink-0 space-y-2">
            {/* 统计与工具栏 */}
            <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-xl font-bold">{t("media.title")}</h1>
                {stats && (
                    <Badge variant="secondary">
                        {tf("media.stats", { files: stats.video_files, size: stats.total_size })}
                    </Badge>
                )}
                {/* 手机上按钮放不进一行，整组换行排成多行 */}
                <div className="ml-auto flex w-full flex-col items-end gap-2 sm:w-auto sm:flex-row sm:flex-wrap sm:justify-end">
                    <Input
                        placeholder={t("media.searchDir")}
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        className="hidden w-44 md:block"
                    />
                    <div className="flex w-full items-center justify-end gap-2 sm:w-auto">
                        <Select
                            value={sortBy}
                            onValueChange={(v) => setSortBy(v as "name" | "mtime" | "size")}
                        >
                            <SelectTrigger className="h-9 w-[110px]" title={t("media.sortBy")}>
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem value="name">{t("media.columnName")}</SelectItem>
                                <SelectItem value="mtime">{t("media.columnModified")}</SelectItem>
                                <SelectItem value="size">{t("media.columnSize")}</SelectItem>
                            </SelectContent>
                        </Select>
                        <button
                            type="button"
                            className={`flex h-8 w-8 items-center justify-center rounded-md border ${
                                sortAsc ? "text-muted-foreground" : "bg-primary text-primary-foreground"
                            }`}
                            title={sortAsc ? t("media.sortDesc") : t("media.sortAsc")}
                            onClick={() => setSortAsc((v) => !v)}
                        >
                            {sortAsc ? (
                                <ArrowDownNarrowWide className="h-4 w-4" />
                            ) : (
                                <ArrowDownUp className="h-4 w-4" />
                            )}
                        </button>
                    </div>
                    <div className="flex gap-0.5 rounded-md border p-0.5">
                        <button
                            className={`rounded px-2 py-1 ${viewMode === "list" ? "bg-primary text-primary-foreground" : "text-muted-foreground"}`}
                            title={t("media.listView")}
                            onClick={() => setViewMode("list")}
                        >
                            <List className="h-4 w-4" />
                        </button>
                        <button
                            className={`rounded px-2 py-1 ${viewMode === "grid" ? "bg-primary text-primary-foreground" : "text-muted-foreground"}`}
                            title={t("media.gridView")}
                            onClick={() => setViewMode("grid")}
                        >
                            <LayoutGrid className="h-4 w-4" />
                        </button>
                    </div>
                    <div className="flex w-full flex-wrap items-center justify-end gap-2 sm:w-auto">
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={selected.size === 0 || uploadMutation.isPending}
                            onClick={() => setUploadOpen(true)}
                            title={t("media.batchUpload")}
                        >
                            <UploadCloud className="h-4 w-4" />
                            <span className="hidden sm:inline">{t("media.batchUpload")}</span>
                        </Button>
                        <LiveUploadDialog onFilesChanged={invalidate} />
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={selected.size === 0 || poseMutation.isPending}
                            onClick={submitPose}
                        >
                            <Sparkles className="h-4 w-4 text-purple-500" />
                            <span className="hidden sm:inline">{t("media.poseSubmit")}</span>
                        </Button>
                        {/* 任务进度入口：与提交按钮区分（ghost+动态徽标），无任务时自动隐藏 */}
                        <PoseTaskPanel />
                        <Button variant="outline" size="sm" onClick={() => setCleanOpen(true)}>
                            <Eraser className="h-4 w-4" />
                            <span className="hidden sm:inline">{t("media.cleanSmall")}</span>
                        </Button>
                        <Button
                            variant="destructive"
                            size="sm"
                            disabled={selected.size === 0}
                            onClick={handleBatchDelete}
                        >
                            <Trash2 className="h-4 w-4" />
                            <span className="hidden sm:inline">
                                {t("media.batchDelete")} ({selected.size})
                            </span>
                            <span className="sm:hidden">{selected.size}</span>
                        </Button>
                    </div>
                </div>
            </div>

            {/* 面包屑：返回上级 + 路径 + 刷新 + 子目录跳转 */}
            <div className="flex items-center gap-1 overflow-x-auto text-sm">
                <button
                    className="flex shrink-0 items-center gap-1 rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-40"
                    title={t("media.up")}
                    disabled={!path}
                    onClick={() => navigate(segments.slice(0, -1).join("/"))}
                >
                    <ArrowLeft className="h-4 w-4" />
                </button>
                <button
                    className="flex shrink-0 items-center gap-1 text-muted-foreground hover:text-foreground"
                    onClick={() => navigate("")}
                >
                    <FolderOpen className="h-4 w-4" />
                    {t("media.breadcrumbRoot")}
                </button>
                {segments.map((seg, i) => (
                    <span key={i} className="flex shrink-0 items-center gap-1">
                        <ChevronRight className="h-3 w-3 text-muted-foreground" />
                        <button
                            className={`whitespace-nowrap ${
                                i === segments.length - 1
                                    ? "font-medium"
                                    : "text-muted-foreground hover:text-foreground"
                            }`}
                            onClick={() => navigate(segments.slice(0, i + 1).join("/"))}
                        >
                            {seg}
                        </button>
                    </span>
                ))}
                <button
                    className="ml-1 flex shrink-0 items-center rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                    title={t("common.refresh")}
                    onClick={() => invalidate()}
                >
                    <RefreshCw className={`h-4 w-4 ${isLoading ? "animate-spin" : ""}`} />
                </button>
                <SubdirJump
                    folders={allItems
                        .filter((i) => i.type === "folder")
                        .map((i) => ({ name: i.name, rel_path: i.rel_path }))}
                    onGoto={navigate}
                />
            </div>
            </div>

            {/* 文件区：独立滚动 */}
            <div className="list-scroll min-h-0 flex-1 overflow-y-auto">
            {isLoading ? (
                <div className="flex justify-center py-20">
                    <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                </div>
            ) : items.length === 0 ? (
                <div className="rounded-lg border border-dashed py-20 text-center text-muted-foreground">
                    {search ? t("media.noResults") : t("media.empty")}
                </div>
            ) : (
                <div className={`media-grid${viewMode === "list" ? " list-mode" : ""}`}>
                    {items.map((item, i) => (
                        <MediaCard
                            key={item.rel_path}
                            item={item}
                            index={i}
                            selected={selected.has(item.rel_path)}
                            lastViewed={lastViewed === item.rel_path}
                            previewing={previewItem?.rel_path === item.rel_path}
                            onOpen={play}
                            onEnter={navigate}
                            onDelete={handleDelete}
                            onToggleSelect={toggleSelect}
                        />
                    ))}
                </div>
            )}
            </div>
            {/* 批量上传对话框：选渠道后把选中项交给自动上传队列 */}
            <Dialog open={uploadOpen} onOpenChange={setUploadOpen}>
                <DialogContent className="max-w-md">
                    <DialogHeader>
                        <DialogTitle>{t("media.batchUpload")}</DialogTitle>
                    </DialogHeader>
                    <div className="space-y-3">
                        <p className="text-xs text-muted-foreground">{t("media.uploadDialogDesc")}</p>
                        <div className="space-y-1.5">
                            <div className="text-sm font-medium">{t("media.uploadChannel")}</div>
                            {channelsQuery.isLoading ? (
                                <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                            ) : (channelsQuery.data?.channels.length ?? 0) === 0 ? (
                                <p className="text-xs text-muted-foreground">{t("media.uploadNoChannel")}</p>
                            ) : (
                                <div className="space-y-2">
                                    {channelsQuery.data!.channels.map((ch) => (
                                        <label
                                            key={ch.provider}
                                            className="flex items-center gap-2 rounded-md border p-2 text-sm"
                                        >
                                            <Checkbox
                                                checked={uploadProviders.includes(ch.provider)}
                                                onCheckedChange={(v) =>
                                                    setUploadProviders((prev) =>
                                                        v
                                                            ? [...new Set([...prev, ch.provider])]
                                                            : prev.filter((p) => p !== ch.provider),
                                                    )
                                                }
                                            />
                                            <span className="font-medium">
                                                {ch.provider === "bilibili" ? "Bilibili" : ch.provider}
                                            </span>
                                            {!ch.enabled && (
                                                <Badge variant="secondary">
                                                    {t("media.uploadDisabledChannel")}
                                                </Badge>
                                            )}
                                            {ch.status === "blocked_auth" && (
                                                <Badge variant="destructive">
                                                    {t("media.uploadBlockedChannel")}
                                                </Badge>
                                            )}
                                            {ch.status === "cooling" && (
                                                <Badge variant="secondary">
                                                    {t("media.uploadRateLimitedChannel")}
                                                </Badge>
                                            )}
                                        </label>
                                    ))}
                                </div>
                            )}
                        </div>
                        <Button
                            className="w-full"
                            disabled={uploadMutation.isPending || uploadProviders.length === 0}
                            onClick={submitUpload}
                        >
                            {uploadMutation.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
                            {t("media.uploadAction")}
                        </Button>
                    </div>
                </DialogContent>
            </Dialog>

            {/* 清理对话框 */}
            <Dialog open={cleanOpen} onOpenChange={setCleanOpen}>
                <DialogContent className="max-w-md">
                    <DialogHeader>
                        <DialogTitle>{t("media.cleanSmall")}</DialogTitle>
                    </DialogHeader>
                    <div className="space-y-3">
                        <div className="space-y-1.5">
                            {t("media.cleanThreshold")}
                            <Input
                                type="number"
                                value={cleanMb}
                                onChange={(e) => setCleanMb(e.target.value)}
                            />
                        </div>
                        <p className="text-xs text-muted-foreground">{t("media.cleanThresholdDesc")}</p>
                        <Button
                            className="w-full"
                            disabled={cleanMutation.isPending}
                            onClick={() => cleanMutation.mutate()}
                        >
                            {cleanMutation.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
                            {t("common.confirm")}
                        </Button>
                    </div>
                </DialogContent>
            </Dialog>

            {/* 预览弹窗：工具栏（上一个/下一个/删除/关闭） */}
            {previewItem && (
                <PlayerDialog
                    item={previewItem}
                    streamUrl={mediaApi.streamUrl}
                    hasPrev={playIdx > 0}
                    hasNext={playIdx >= 0 && playIdx < previewQueue.length - 1}
                    onPrev={() => {
                        const t = previewQueue[playIdx - 1]
                        if (t) play(t)
                    }}
                    onNext={() => {
                        const t = previewQueue[playIdx + 1]
                        if (t) play(t)
                    }}
                    onClose={() => setPreviewItem(null)}
                    onDelete={(rel) => {
                        // 播放器内删除不弹确认（列表卡片的删除仍保留确认）；
                        // 删当前项后自动切到下一项（末项退上一项，无剩余关闭），高亮随 play 更新
                        const idx = previewQueue.findIndex((i) => i.rel_path === rel)
                        const next = previewQueue[idx + 1] ?? previewQueue[idx - 1] ?? null
                        deleteMutation.mutate(rel)
                        if (next) play(next)
                        else {
                            setPreviewItem(null)
                            setLastViewed(null)
                        }
                    }}
                />
            )}
        </div>
    )
}


/** 大图标卡片（Frostcast 风格）：16:10 缩略图区 + 居中播放钮 + 时长角标 + 元信息 tags */
function MediaCard({
    item,
    index,
    selected,
    lastViewed,
    previewing,
    onOpen,
    onEnter,
    onDelete,
    onToggleSelect,
}: {
    item: MediaItem
    index: number
    selected: boolean
    lastViewed: boolean
    previewing: boolean
    onOpen: (item: MediaItem) => void
    onEnter: (rel: string) => void
    onDelete: (item: MediaItem) => void
    onToggleSelect: (rel: string) => void
}) {
    const { t } = useI18n()
    const meta = useVideoMeta(item.type === "video" ? item.rel_path : null, item.type)

    const onClick = () => {
        if (item.type === "folder") onEnter(item.rel_path)
        else onOpen(item)
    }

    const cls = [
        "media-card",
        selected ? "selected" : "",
        lastViewed && !previewing ? "last-viewed" : "",
        previewing ? "selected" : "",
    ]
        .filter(Boolean)
        .join(" ")

    return (
        <article className={cls} onClick={onClick} data-testid={`media-item-${item.rel_path}`}>
            {/* 勾选框：网格模式叠在缩略图左上角；列表模式由 CSS 移到卡片左缘独立列 */}
            <Checkbox
                className="media-check absolute left-2 top-2 z-10 grid h-6 w-6 place-items-center rounded-md bg-black/40 ring-offset-0 data-[state=checked]:bg-black/60"
                checked={selected}
                onCheckedChange={() => onToggleSelect(item.rel_path)}
                title={t("media.select")}
                onClick={(e) => e.stopPropagation()}
            />
            <div
                className={`media-thumb ${
                    item.type === "folder" ? "folder-thumb" : item.type === "image" ? "" : `g${index % 6}`
                }`}
            >
                {item.type === "folder" ? (
                    <>
                        <Folder className="h-14 w-14 fill-primary/20 text-primary/80" />
                        <span className="count-badge">
                            {item.count ?? 0} {t("media.items")}
                            {item.size ? ` · ${item.size}` : ""}
                        </span>
                    </>
                ) : item.type === "image" ? (
                    <>
                        <img src={mediaApi.streamUrl(item.rel_path)} alt={item.name} loading="lazy" />
                        <span className="dur-badge">{t("media.image")}</span>
                    </>
                ) : (
                    <>
                        <span className="play-btn">
                            {/* 三角形视觉重心偏左，右移 3px 补偿（原版同款） */}
                            <Play className="ml-[3px] h-5 w-5 fill-white" />
                        </span>
                        <span className="dur-badge">{meta?.duration ?? "…"}</span>
                    </>
                )}
            </div>
            <div className="meta-row">
                <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium" title={item.name}>
                        {item.name}
                    </div>
                </div>
                <div className="flex w-full flex-wrap items-center gap-1.5">
                    {item.type !== "folder" && <span className="tag">{item.ext}</span>}
                    {meta?.resolution && <span className="tag">{meta.resolution}</span>}
                    {item.size && <span className="tag">{item.size}</span>}
                    <span className="tag">{formatTimestamp(item.mtime)}</span>
                    {item.type !== "folder" && (
                        <button
                            className="media-del ml-auto rounded p-1 text-muted-foreground hover:bg-accent hover:text-red-500"
                            title={t("common.delete")}
                            onClick={(e) => {
                                e.stopPropagation()
                                onDelete(item)
                            }}
                        >
                            <Trash2 className="h-3.5 w-3.5" />
                        </button>
                    )}
                </div>
            </div>
        </article>
    )
}

/** 子目录快速跳转下拉（Popover 走 Portal 渲染，避免被面包屑 overflow-x-auto 裁剪） */
function SubdirJump({
    folders,
    onGoto,
}: {
    folders: Array<{ name: string; rel_path: string }>
    onGoto: (rel: string) => void
}) {
    const { t } = useI18n()
    const [open, setOpen] = useState(false)

    if (folders.length === 0) return null

    return (
        <Popover open={open} onOpenChange={setOpen}>
            <PopoverTrigger asChild>
                <button
                    type="button"
                    className="flex shrink-0 items-center gap-1 rounded px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                    {t("media.subdirs")} ({folders.length})
                    <ChevronRight
                        className={`h-3 w-3 transition-transform ${open ? "rotate-90" : "-rotate-90"}`}
                    />
                </button>
            </PopoverTrigger>
            <PopoverContent align="start" className="max-h-64 w-56 overflow-y-auto p-1">
                {folders.map((f) => (
                    <button
                        key={f.rel_path}
                        type="button"
                        className="flex w-full items-center gap-2 truncate rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                        onClick={() => {
                            setOpen(false)
                            onGoto(f.rel_path)
                        }}
                    >
                        <Folder className="h-4 w-4 shrink-0 text-blue-500" />
                        <span className="truncate">{f.name}</span>
                    </button>
                ))}
            </PopoverContent>
        </Popover>
    )
}
