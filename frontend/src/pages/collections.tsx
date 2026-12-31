import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Loader2, Pause, Play, RefreshCw } from "lucide-react"
import { useRef, useState } from "react"
import { Link } from "react-router-dom"
import { douyinApi } from "@/api"
import type { CollectionMode } from "@/api/types"
import { useConfirm } from "@/components/confirm-dialog"
import { Badge } from "@/components/ui/badge"
import { UploadStatus, uploadPolicy } from "@/components/upload-status"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Progress } from "@/components/ui/progress"
import { Switch } from "@/components/ui/switch"
import { Skeleton } from "@/components/ui/skeleton"
import { formatDateTime, translateError, useI18n } from "@/i18n"
import { toast } from "@/lib/toast"
import { fmtBytes } from "@/lib/utils"

const PAGE_SIZE = 20
const METRICS = ["pages", "scanned", "downloaded", "skipped", "failed"] as const

export default function CollectionsPage() {
    const { t, tf, lang } = useI18n()
    const confirm = useConfirm()
    const client = useQueryClient()
    const [page, setPage] = useState(1)
    const history = useRef<HTMLElement>(null)
    const query = useQuery({
        queryKey: ["douyin-collections", page],
        queryFn: () => douyinApi.collections((page - 1) * PAGE_SIZE, PAGE_SIZE),
        placeholderData: keepPreviousData,
        refetchOnWindowFocus: true,
        refetchInterval: ({ state: { data } }) =>
            data?.state === "running" ||
            data?.state === "pausing" ||
            data?.upload?.state === "uploading" ||
            data?.upload?.state === "retrying" ||
            (data?.upload?.state === "idle" && data.upload.pending > 0)
                ? 1500
                : data?.schedule?.next_at
                    ? Math.max(1500, Math.min(30000, data.schedule.next_at * 1000 - Date.now() + 500))
                    : false,
    })
    const action = useMutation({
        mutationFn: douyinApi.collectionAction,
        onError: (error) => toast.error(translateError(error.message)),
        onSettled: () => client.invalidateQueries({ queryKey: ["douyin-collections"] }),
    })
    const uploadAction = useMutation({
        mutationFn: douyinApi.collectionUploadAction,
        onError: (error) => toast.error(translateError(error.message)),
        onSettled: () => client.invalidateQueries({ queryKey: ["douyin-collections"] }),
    })
    const [draft, setDraft] = useState<string | null>(null)
    const updateSchedule = useMutation({
        mutationFn: douyinApi.collectionSchedule,
        onError: (error) => toast.error(translateError(error.message)),
        onSuccess: async () => {
            await client.invalidateQueries({ queryKey: ["douyin-collections"] })
            setDraft(null)
        },
    })
    const { data, error } = query
    const schedule = data?.schedule
    const minutes = Number(draft ?? schedule?.interval_minutes)
    const valid = Number.isInteger(minutes) && minutes >= 5 && minutes <= 10080
    const next = schedule?.next_at ? formatDateTime(new Date(schedule.next_at * 1000).toISOString(), lang) : ""
    const paused = data?.state === "paused"
    const busy = action.isPending || query.isPlaceholderData || !!error
    const percent = data && data.size > 0 ? Math.min(100, (data.bytes / data.size) * 100) : null
    const pageCount = Math.ceil((data?.total ?? 0) / PAGE_SIZE)
    const failedUploads = (data?.history ?? []).filter((item) => item.upload_status === "failed")

    function changePage(next: number) {
        setPage(next)
        history.current?.scrollIntoView({ block: "start" })
    }

    async function start(mode: CollectionMode) {
        if (paused) {
            const replace = await confirm({
                description: t("collections.replaceCheckpoint"),
                confirmText: t(`collections.${mode}`),
            })
            if (!replace) return
        }
        action.mutate(mode)
    }

    async function enableUpload() {
        const policy = uploadPolicy(data?.upload ?? {}, "抖音收藏")
        const ok = await confirm({
            description: tf("collections.upload.enableConfirm", {
                dir: policy.dir,
                cleanup: t(policy.cleanup),
            }),
            confirmText: t("collections.upload.enable"),
        })
        if (ok) uploadAction.mutate("enable")
    }

    return (
        <div className="flex flex-col gap-4">
            <header className="flex items-center justify-between gap-2">
                <h1 className="text-xl font-bold">{t("collections.title")}</h1>
                <Button variant="outline" size="sm" disabled={query.isFetching} onClick={() => query.refetch()}>
                    <RefreshCw className={query.isFetching ? "animate-spin" : ""} />
                    {t("common.refresh")}
                </Button>
            </header>
            {error && <p role="alert" className="break-words text-sm text-destructive">{translateError(error.message)}</p>}
            {query.isPending && <Skeleton className="h-56 w-full" />}
            {data && (
                <>
                    <Card>
                        <CardContent className="space-y-4 p-4">
                            <div className="flex flex-wrap items-center justify-between gap-3">
                                <div role="status" className="flex items-center gap-2 text-sm font-medium">
                                    <Badge variant={data.state === "running" ? "default" : "secondary"}>
                                        {t(`collections.state.${data.state}`)}
                                    </Badge>
                                    {data.state !== "idle" && t(`collections.${data.mode}`)}
                                    {action.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                                </div>
                                <div className="flex flex-wrap gap-2">
                                    {data.state === "running" || data.state === "pausing" ? (
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            disabled={busy || data.state === "pausing"}
                                            onClick={() => action.mutate("pause")}
                                        >
                                            <Pause />{t("collections.pause")}
                                        </Button>
                                    ) : (
                                        <>
                                            {paused && (
                                                <Button size="sm" disabled={busy} onClick={() => action.mutate("resume")}>
                                                    <Play />{t("collections.resume")}
                                                </Button>
                                            )}
                                            <Button
                                                size="sm"
                                                variant={paused ? "outline" : "default"}
                                                disabled={busy}
                                                onClick={() => start("incremental")}
                                            >
                                                {t("collections.incremental")}
                                            </Button>
                                            <Button
                                                size="sm"
                                                variant="outline"
                                                disabled={busy}
                                                onClick={() => start("full")}
                                            >
                                                {t("collections.full")}
                                            </Button>
                                        </>
                                    )}
                                </div>
                            </div>
                            {data.reason && !(data.reason === "network" && next) && (
                                <p role="status" className="rounded-md bg-muted p-3 text-sm">
                                    {t(`collections.reason.${data.reason}`)}
                                    {data.reason === "login_required" && (
                                        <Link className="ml-2 text-primary underline" to="/settings">{t("following.goSettings")}</Link>
                                    )}
                                </p>
                            )}
                            {schedule && (
                                <div className="space-y-2 rounded-md border p-3 text-sm">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <label className="flex items-center gap-2 font-medium">
                                            <Switch
                                                checked={schedule.enabled}
                                                disabled={busy || updateSchedule.isPending || (!schedule.enabled && !valid)}
                                                onCheckedChange={(enabled) => updateSchedule.mutate({
                                                    enabled, interval_minutes: enabled ? minutes : schedule.interval_minutes,
                                                })}
                                            />
                                            {t("collections.auto")}
                                        </label>
                                        <div className="flex flex-wrap items-center gap-2">
                                            <label htmlFor="auto-interval">{t("collections.interval")}</label>
                                            <Input
                                                id="auto-interval" className="h-9 w-24" type="number" inputMode="numeric"
                                                min={5} max={10080} step={1} value={draft ?? schedule.interval_minutes}
                                                disabled={busy || updateSchedule.isPending}
                                                onChange={(e) => setDraft(e.target.value)}
                                            />
                                            {draft !== null && minutes !== schedule.interval_minutes && (
                                                <Button size="sm" variant="outline"
                                                    disabled={!valid || busy || updateSchedule.isPending}
                                                    onClick={() => updateSchedule.mutate({
                                                        enabled: schedule.enabled, interval_minutes: minutes,
                                                    })}
                                                >{t("common.save")}</Button>
                                            )}
                                        </div>
                                    </div>
                                    {!valid && <p role="alert" className="text-destructive">{t("collections.intervalRange")}</p>}
                                    {schedule.enabled && (
                                        <p role="status" className={paused ? "text-destructive" : "text-muted-foreground"}>
                                            {next
                                                ? tf(paused ? "collections.autoRetry" : "collections.autoNext", { time: next })
                                                : t(paused ? "collections.autoPaused" : "collections.autoRunning")}
                                        </p>
                                    )}
                                    <p className="text-xs leading-relaxed text-muted-foreground">{t("collections.autoHint")}</p>
                                </div>
                            )}
                            <dl className="grid grid-cols-3 gap-3 sm:grid-cols-5">
                                {METRICS.map((key) => (
                                    <div key={key}>
                                        <dt className="text-xs text-muted-foreground">{t(`collections.${key}`)}</dt>
                                        <dd className="text-lg font-semibold tabular-nums">{data[key]}</dd>
                                    </div>
                                ))}
                            </dl>
                            {data.current && (
                                <div className="space-y-2 text-sm">
                                    <p className="line-clamp-2 break-all">{data.current}</p>
                                    <div className="flex flex-wrap justify-between gap-2 text-xs tabular-nums text-muted-foreground">
                                        {data.parts > 0 && tf("collections.part", { part: data.part, parts: data.parts })}
                                        <span>{fmtBytes(data.bytes)}{data.size > 0 && ` / ${fmtBytes(data.size)}`}</span>
                                    </div>
                                    {percent !== null && (
                                        <Progress
                                            className="h-2"
                                            aria-label={data.current}
                                            aria-valuenow={Math.round(percent)}
                                            value={percent}
                                        />
                                    )}
                                </div>
                            )}
                            <div className="space-y-1 border-t pt-3 text-xs leading-relaxed text-muted-foreground">
                                <p>{t("collections.modesHint")}</p>
                                <p>{t("collections.skipHint")}</p>
                            </div>
                        </CardContent>
                    </Card>
                    {data.upload && (
                        <Card>
                            <CardContent className="space-y-4 p-4">
                                <UploadStatus
                                    upload={data.upload}
                                    title={t("collections.upload.title")}
                                    busy={uploadAction.isPending}
                                >
                                    {data.upload.state === "disabled" ? (
                                        <Button
                                            size="sm"
                                            disabled={busy || uploadAction.isPending || !data.upload.ready}
                                            onClick={enableUpload}
                                        >
                                            {t("collections.upload.enable")}
                                        </Button>
                                    ) : data.upload.state === "paused" ? (
                                        <Button
                                            size="sm"
                                            disabled={busy || uploadAction.isPending || !data.upload.ready}
                                            onClick={() => uploadAction.mutate("resume")}
                                        >
                                            <Play />{t("collections.upload.resume")}
                                        </Button>
                                    ) : (
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            disabled={busy || uploadAction.isPending || data.upload.reason === "manual"}
                                            onClick={() => uploadAction.mutate("pause")}
                                        >
                                            <Pause />{t("collections.upload.pause")}
                                        </Button>
                                    )}
                                </UploadStatus>
                                {failedUploads.length > 0 && (
                                    <div className="space-y-1 border-t pt-3">
                                        <p className="text-xs text-muted-foreground">
                                            {tf("collections.upload.failedRecent", { count: failedUploads.length })}
                                        </p>
                                        <ul className="space-y-1">
                                            {failedUploads.map((item) => (
                                                <li key={item.id} className="truncate text-sm" title={item.title}>
                                                    {item.title || item.id}
                                                </li>
                                            ))}
                                        </ul>
                                    </div>
                                )}
                            </CardContent>
                        </Card>
                    )}
                    <section ref={history} aria-busy={query.isPlaceholderData}>
                        <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-2 bg-background py-2">
                            <h2 className="font-semibold">
                                {t("collections.history")}{" "}
                                <span className="text-sm font-normal text-muted-foreground">
                                    {tf("collections.total", { count: data.total })}
                                </span>
                            </h2>
                            {pageCount > 1 && (
                                <div className="flex items-center gap-2 text-xs">
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        disabled={page === 1 || query.isPlaceholderData}
                                        onClick={() => changePage(page - 1)}
                                    >
                                        {t("following.prevPage")}
                                    </Button>
                                    {tf("following.pageOfTotal", { page, max: pageCount })}
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        disabled={page >= pageCount || query.isPlaceholderData}
                                        onClick={() => changePage(page + 1)}
                                    >
                                        {t("following.nextPage")}
                                    </Button>
                                </div>
                            )}
                        </div>
                        <Card>
                            {data.history.length === 0 && (
                                <p className="p-6 text-center text-sm text-muted-foreground">{t("collections.empty")}</p>
                            )}
                            <ul className="divide-y">
                                {data.history.map((item) => (
                                    <li key={item.id} className="flex flex-col gap-1 p-3 text-sm sm:flex-row sm:items-center sm:gap-4">
                                        <div className="min-w-0 flex-1">
                                            <p className="truncate font-medium" title={item.title}>{item.title || item.id}</p>
                                            <p className="truncate text-xs text-muted-foreground">{item.author}</p>
                                        </div>
                                        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                                            <Badge variant="outline">{t(`collections.${item.kind}`)}</Badge>
                                            <Badge
                                                variant={
                                                    item.upload_status === "failed"
                                                        ? "destructive"
                                                        : item.upload_status === "uploaded"
                                                            ? "default"
                                                            : "secondary"
                                                }
                                            >
                                                {t(`collections.upload.status.${item.upload_status}`)}
                                            </Badge>
                                            {tf("collections.files", { count: item.files })}
                                            <span className="ml-auto tabular-nums sm:ml-2">
                                                {formatDateTime(new Date(item.completed_at * 1000).toISOString(), lang)}
                                            </span>
                                        </div>
                                    </li>
                                ))}
                            </ul>
                        </Card>
                    </section>
                </>
            )}
        </div>
    )
}
