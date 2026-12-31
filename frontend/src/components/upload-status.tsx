import { Loader2 } from "lucide-react"
import type { ReactNode } from "react"
import type { CollectionUpload, LiveUpload } from "@/api/types"
import { Badge } from "@/components/ui/badge"
import { Progress } from "@/components/ui/progress"
import { formatDateTime, useI18n } from "@/i18n"
import { fmtBytes } from "@/lib/utils"

/** 旧后端响应没有 remote_dir/verify/delete_local，按原行为（回读校验后清理本地）回退 */
export function uploadPolicy(
    upload: Pick<CollectionUpload, "remote_dir" | "verify" | "delete_local">,
    defaultDir: string,
) {
    const verify = upload.verify ?? true
    const deleteLocal = verify && (upload.delete_local ?? true)
    return {
        dir: (upload.remote_dir ?? defaultDir).replace(/^115:/, "").replace(/\/+$/, ""),
        cleanup: deleteLocal
            ? "collections.upload.cleanup.verifyDelete"
            : verify
                ? "collections.upload.cleanup.verifyKeep"
                : "collections.upload.cleanup.noVerify",
    }
}

interface UploadStatusProps {
    upload: CollectionUpload | LiveUpload
    title?: string
    busy: boolean
    children: ReactNode
}

export function UploadStatus({ upload, title, busy, children }: UploadStatusProps) {
    const { t, tf, lang } = useI18n()
    const live = "skipped" in upload
    const state = live && upload.state === "idle" && upload.pending > 0 ? "uploading" : upload.state
    const percent = upload.size > 0 ? Math.min(100, (upload.bytes / upload.size) * 100) : null
    const files = live ? "media.liveUploadFiles" : "collections.upload"
    const metrics = [
        [t(`${files}.pending`), upload.pending],
        [t(`${files}.uploaded`), upload.uploaded],
        [t("collections.upload.attempts"), upload.attempts],
    ]
    if (live) metrics.push([t("media.liveUploadFiles.skipped"), upload.skipped])
    const reason = live && (upload.reason === "manual" || upload.reason === "storage")
        ? `media.liveUploadReason.${upload.reason}`
        : `collections.upload.reason.${upload.reason}`

    return (
        <>
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div role="status" className="flex items-center gap-2 text-sm font-medium">
                    {title}
                    <Badge variant={state === "uploading" || state === "scanning" ? "default" : "secondary"}>
                        {t(`collections.upload.state.${state}`)}
                    </Badge>
                    {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                </div>
                <div className="flex flex-wrap gap-2">{children}</div>
            </div>
            {!upload.ready && upload.reason !== "unavailable" && (
                <p role="status" className="rounded-md bg-muted p-3 text-sm">
                    {t("collections.upload.notReady")}
                </p>
            )}
            {upload.reason && (
                <p role="status" className="rounded-md bg-muted p-3 text-sm">
                    {t(reason)}
                </p>
            )}
            {!live && (upload.state === "uploading" || upload.state === "retrying") && (
                <p className="text-xs text-muted-foreground">{t("collections.upload.pauseHint")}</p>
            )}
            {upload.state === "retrying" && upload.retry_at > 0 && (
                <p className="text-xs text-muted-foreground">
                    {tf("collections.upload.retryAt", {
                        time: formatDateTime(new Date(upload.retry_at * 1000).toISOString(), lang),
                    })}
                </p>
            )}
            <dl className={live ? "grid grid-cols-2 gap-3 sm:grid-cols-4" : "grid grid-cols-3 gap-3"}>
                {metrics.map(([label, value]) => (
                    <div key={label}>
                        <dt className="text-xs text-muted-foreground">{label}</dt>
                        <dd className="text-lg font-semibold tabular-nums">{value}</dd>
                    </div>
                ))}
            </dl>
            {upload.current && (
                <div className="space-y-2 text-sm">
                    <p className={live ? "break-all" : "line-clamp-2 break-all"}>{upload.current}</p>
                    <div className="flex flex-wrap justify-between gap-2 text-xs tabular-nums text-muted-foreground">
                        {upload.stage && t(`collections.upload.stage.${upload.stage}`)}
                        <span>
                            {fmtBytes(upload.bytes)}
                            {upload.size > 0 && ` / ${fmtBytes(upload.size)}`}
                        </span>
                    </div>
                    {percent !== null && (
                        <Progress
                            className="h-2"
                            aria-label={upload.current}
                            aria-valuenow={Math.round(percent)}
                            value={percent}
                        />
                    )}
                </div>
            )}
            {upload.queue.length > 0 && (
                <div className="space-y-1 border-t pt-3">
                    <p className="text-xs text-muted-foreground">
                        {tf(`${files}.queue`, { count: upload.pending })}
                    </p>
                    <ul className="space-y-1">
                        {upload.queue.slice(0, 10).map((item) => (
                            <li
                                key={item.id}
                                className={live ? "break-all text-sm" : "truncate text-sm"}
                                title={item.title || item.id}
                            >
                                {item.title || item.id}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
        </>
    )
}
