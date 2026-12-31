import { useMutation, useQuery } from "@tanstack/react-query"
import { HardDriveUpload, Pause, Play } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { mediaApi } from "@/api"
import type { LiveUpload } from "@/api/types"
import { useConfirm } from "@/components/confirm-dialog"
import { UploadStatus, uploadPolicy } from "@/components/upload-status"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { translateError, useI18n } from "@/i18n"
import { toast } from "@/lib/toast"

// 刚恢复或切换文件时，队列会短暂处于 idle。
function isActive(upload?: LiveUpload) {
    return !!upload && upload.state !== "paused" && (upload.state !== "idle" || upload.pending > 0)
}

export function LiveUploadDialog({ onFilesChanged }: { onFilesChanged: () => void }) {
    const { t, tf } = useI18n()
    const confirm = useConfirm()
    const [open, setOpen] = useState(false)
    const query = useQuery({
        queryKey: ["media-live-uploads"],
        queryFn: mediaApi.liveUploads,
        enabled: ({ state }) => open || isActive(state.data),
        refetchOnWindowFocus: true,
        refetchInterval: ({ state }) => isActive(state.data) ? 1500 : false,
    })
    const action = useMutation({
        mutationFn: mediaApi.liveUploadAction,
        onError: (error) => toast.error(translateError(error.message)),
        onSettled: () => query.refetch(),
    })
    const { data } = query
    const lastUploaded = useRef(data?.uploaded)
    useEffect(() => {
        if (!data || lastUploaded.current === data.uploaded) return
        if (lastUploaded.current !== undefined) onFilesChanged()
        lastUploaded.current = data.uploaded
    }, [data, onFilesChanged])

    const busy = action.isPending || !!query.error
    const paused = data?.state === "paused"
    const canResume = paused && data.pending > 0
    const runLabel = t(paused ? "media.liveUploadRunAgain" : "media.liveUploadRunOnce")

    async function runOnce() {
        const policy = uploadPolicy(data ?? {}, "抖音直播")
        const ok = await confirm({
            description: [
                paused && t("media.liveUploadReplaceConfirm"),
                tf("media.liveUploadConfirm", { dir: policy.dir, cleanup: t(policy.cleanup) }),
            ].filter(Boolean).join(" "),
            confirmText: runLabel,
            destructive: true,
        })
        if (ok) action.mutate("start")
    }

    return (
        <Dialog open={open} onOpenChange={setOpen}>
            <DialogTrigger asChild>
                <Button variant="outline" className="media-live-upload">
                    <HardDriveUpload />{t("media.liveUpload")}
                </Button>
            </DialogTrigger>
            <DialogContent className="grid-cols-1">
                <DialogHeader>
                    <DialogTitle>{t("media.liveUpload")}</DialogTitle>
                    <DialogDescription className="text-xs">{t("media.liveUploadHint")}</DialogDescription>
                </DialogHeader>
                {query.error && (
                    <p role="alert" className="break-words text-sm text-destructive">
                        {translateError(query.error.message)}
                    </p>
                )}
                {query.isPending && <Skeleton className="h-40 w-full" />}
                {data && (
                    <UploadStatus upload={data} busy={action.isPending}>
                        {isActive(data) ? (
                            <Button
                                size="sm"
                                variant="outline"
                                disabled={busy || data.reason === "manual" || data.state === "scanning"}
                                onClick={() => action.mutate("pause")}
                            >
                                <Pause />{t("collections.upload.pause")}
                            </Button>
                        ) : (
                            <>
                                {canResume && (
                                    <Button
                                        size="sm"
                                        disabled={busy || !data.ready || query.isFetching}
                                        onClick={() => action.mutate("resume")}
                                    >
                                        <Play />{t("collections.upload.resume")}
                                    </Button>
                                )}
                                <Button
                                    size="sm"
                                    variant={canResume ? "outline" : "default"}
                                    disabled={busy || !data.ready || query.isFetching}
                                    onClick={runOnce}
                                >
                                    {runLabel}
                                </Button>
                            </>
                        )}
                    </UploadStatus>
                )}
            </DialogContent>
        </Dialog>
    )
}
