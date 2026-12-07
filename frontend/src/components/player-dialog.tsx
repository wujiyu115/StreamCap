import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Maximize, Minimize, RotateCcw, Smartphone, Trash2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"

import type { MediaItem } from "@/api/types"
import { Button } from "@/components/ui/button"
import { useI18n } from "@/i18n"

const TS_RE = /\.(ts|m2ts|mts|flv)$/i

interface PlayerDialogProps {
    item: MediaItem
    streamUrl: (relPath: string) => string
    hasPrev: boolean
    hasNext: boolean
    onPrev: () => void
    onNext: () => void
    onClose: () => void
    onDelete: (relPath: string) => void
    duration?: string
    resolution?: string
}

/** 媒体预览弹窗（Frostcast 布局）：
 * - 工具栏悬浮在视频顶部（渐变黑底，不占布局、避开原生 controls）
 * - 可折叠：收起后只留展开小按钮
 * - 全屏按钮：整个预览弹窗进 Fullscreen API，工具栏和提示仍可见
 * - 强制横屏：竖屏视频 CSS 旋转 90°；全屏内尝试系统 orientation lock
 * - ←/→ 键切换上一个/下一个，Esc 关闭 */
export function PlayerDialog({
    item,
    streamUrl,
    hasPrev,
    hasNext,
    onPrev,
    onNext,
    onClose,
    onDelete,
    duration,
    resolution,
}: PlayerDialogProps) {
    const { t } = useI18n()
    const videoRef = useRef<HTMLVideoElement | null>(null)
    const overlayRef = useRef<HTMLDivElement | null>(null)
    const stageRef = useRef<HTMLDivElement | null>(null)
    const [rotate, setRotate] = useState(false)
    const [barOpen, setBarOpen] = useState(true)
    const [isFullscreen, setIsFullscreen] = useState(false)
    const barRef = useRef<HTMLDivElement | null>(null)

    // 键盘导航与 Esc 关闭
    useEffect(() => {
        const onKey = (e: KeyboardEvent) => {
            if (e.key === "Escape") {
                // 全屏态下 Esc 先退全屏（浏览器默认行为），非全屏关弹窗
                if (!document.fullscreenElement) onClose()
            } else if (e.key === "ArrowLeft" && hasPrev) onPrev()
            else if (e.key === "ArrowRight" && hasNext) onNext()
        }
        document.addEventListener("keydown", onKey)
        return () => document.removeEventListener("keydown", onKey)
    }, [onClose, onPrev, onNext, hasPrev, hasNext])

    // fullscreenchange 同步状态（Esc 退出全屏时收通知）
    useEffect(() => {
        const onFs = () => setIsFullscreen(Boolean(document.fullscreenElement))
        document.addEventListener("fullscreenchange", onFs)
        return () => document.removeEventListener("fullscreenchange", onFs)
    }, [])

    // 预览期间全局提示要避开悬浮工具栏（按钮、标题都在那儿，贴顶会盖住）：
    // 把工具栏的真实占位写成 CSS 变量，由 index.css 里 toaster 的规则消费。
    // 正常模式按工具栏底部下移；横屏旋转后工具栏竖在侧边，改成让出那一条。
    useEffect(() => {
        const root = document.documentElement
        const update = () => {
            const bar = barRef.current
            if (!bar) return
            const rect = bar.getBoundingClientRect()
            const gap = 8
            const barOnRight = rect.left + rect.width / 2 > window.innerWidth / 2
            root.style.setProperty(
                "--preview-toast-top",
                `${Math.round(Math.max(16, rect.bottom + gap))}px`,
            )
            root.style.setProperty(
                "--preview-toast-left",
                `${Math.round(Math.max(16, barOnRight ? 16 : rect.right + gap))}px`,
            )
            root.style.setProperty(
                "--preview-toast-right",
                `${Math.round(Math.max(16, barOnRight ? window.innerWidth - rect.left + gap : 16))}px`,
            )
            root.dataset.previewToasts = rotate ? "rot" : "top"
        }
        update()
        // 载体高度一变（视频加载完、折叠/展开、全屏、旋屏）工具栏的视口占位就会变，
        // 所以舞台和工具栏都要监听——只盯工具栏会漏掉「视频加载后舞台从矮变高」这种位置偏移
        const observer = new ResizeObserver(update)
        for (const el of [barRef.current, stageRef.current]) {
            if (el) observer.observe(el)
        }
        window.addEventListener("resize", update)
        document.addEventListener("fullscreenchange", update)
        return () => {
            observer.disconnect()
            window.removeEventListener("resize", update)
            document.removeEventListener("fullscreenchange", update)
            delete root.dataset.previewToasts
            for (const name of ["--preview-toast-top", "--preview-toast-left", "--preview-toast-right"]) {
                root.style.removeProperty(name)
            }
        }
    }, [rotate])

    // 播放器打开期间锁页级滚动：overlay 是 main 的 DOM 后代，滚轮/触摸会链式滚到 main
    // （移动端 main 因底部导航预留的 padding-bottom 而可滚，背景页面会被顶走；原版锁 body 同理）
    useEffect(() => {
        const main = document.querySelector("main")
        if (!main) return
        const prev = main.style.overflow
        main.style.overflow = "hidden"
        return () => {
            main.style.overflow = prev
        }
    }, [])

    // 切换媒体时复位旋转
    useEffect(() => {
        setRotate(false)
    }, [item.rel_path])

    // 视频源装载：.ts/.flv 走 mpegts.js（MSE 解封装），其余原生 src；失败回退原生
    useEffect(() => {
        if (item.type !== "video") return
        const video = videoRef.current
        if (!video) return
        const url = streamUrl(item.rel_path)
        let player: { destroy: () => void } | null = null
        let cancelled = false

        const safePlay = (v: HTMLVideoElement) => {
            v.play().catch(() => undefined)
        }

        if (TS_RE.test(item.name)) {
            import("mpegts.js")
                .then(({ default: mpegts }) => {
                    if (cancelled || !videoRef.current || !mpegts.isSupported()) return
                    const p = mpegts.createPlayer(
                        { type: "mpegts", url, isLive: false },
                        { enableStashBuffer: false },
                    )
                    p.on(mpegts.Events.ERROR, () => {
                        if (cancelled) return
                        try {
                            p.destroy()
                        } catch {
                            /* noop */
                        }
                        player = null
                        video.src = url
                        safePlay(video)
                    })
                    p.attachMediaElement(video)
                    p.load()
                    safePlay(video)
                    player = p
                })
                .catch(() => {
                    video.src = url
                    safePlay(video)
                })
        } else {
            video.src = url
            safePlay(video)
        }

        return () => {
            cancelled = true
            if (player) {
                try {
                    player.destroy()
                } catch {
                    /* noop */
                }
            }
            video.removeAttribute("src")
            video.load()
        }
    }, [item.rel_path, item.name, item.type, streamUrl])

    const toggleFullscreen = useCallback(async () => {
        try {
            if (document.fullscreenElement) {
                await document.exitFullscreen()
            } else if (overlayRef.current) {
                await overlayRef.current.requestFullscreen()
            }
        } catch {
            /* 浏览器限制（如非用户手势）时静默 */
        }
    }, [])

    // 强制横屏：CSS 旋转；全屏内尝试系统 orientation lock
    const toggleRotate = useCallback(async () => {
        const next = !rotate
        setRotate(next)
        try {
            const orientation = screen.orientation as ScreenOrientation & {
                lock?: (o: string) => Promise<void>
            }
            if (orientation?.lock && document.fullscreenElement) {
                await orientation.lock(next ? "landscape" : "portrait")
            }
        } catch {
            /* 仅全屏内可锁，失败走纯 CSS 旋转 */
        }
    }, [rotate])

    // 退出全屏（关闭弹窗/切媒体时避免残留全屏）
    const exitFullscreen = useCallback(() => {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => undefined)
    }, [])
    useEffect(() => {
        return exitFullscreen
    }, [exitFullscreen])

    const isImage = item.type === "image"
    const metaParts = [item.ext, resolution, duration].filter(Boolean).join(" · ")

    // 工具栏按钮：桌面 32px，移动端 44px 触控目标（原版同款）
    const iconBtn =
        "h-11 w-11 shrink-0 border-white/20 bg-white/15 text-white hover:bg-white/30 hover:text-white disabled:opacity-30 md:h-8 md:w-8"

    return (
        <div
            ref={overlayRef}
            data-fullscreen-toasts
            className="player-overlay fixed inset-0 z-50 grid place-items-center bg-black/90 p-2 backdrop-blur-sm sm:p-6"
            role="dialog"
            aria-modal="true"
            onClick={(e) => {
                if (e.target === e.currentTarget) onClose()
            }}
        >
            {/* 横屏旋转只作用于舞台，提示仍按视口定位。 */}
            <div
                ref={stageRef}
                className={`player-stage relative w-full max-w-4xl overflow-hidden rounded-lg border border-white/10 bg-black shadow-2xl ${
                    rotate ? "rot" : ""
                }`}
            >
                {isImage ? (
                    <img
                        src={streamUrl(item.rel_path)}
                        alt={item.name}
                        className="player-media h-full w-full object-contain"
                        onClick={toggleRotate}
                    />
                ) : (
                    <video
                        ref={videoRef}
                        controls
                        playsInline
                        preload="metadata"
                        className="player-media h-full w-full bg-black"
                    />
                )}

                {/* 悬浮工具栏：顶部渐变，收起后只留展开按钮（player-stagebar 供安全区 CSS 用） */}
                <div
                    ref={barRef}
                    className={
                        barOpen
                            ? "player-stagebar absolute inset-x-0 top-0 z-10 flex items-center gap-2 bg-gradient-to-b from-black/70 to-transparent p-3"
                            : "player-stagebar absolute inset-x-0 top-0 z-10 flex justify-end p-2"
                    }
                >
                    {barOpen && (
                        <>
                            <div className="min-w-0 flex-1" onClick={(e) => e.stopPropagation()}>
                                <div className="truncate text-sm font-semibold text-white drop-shadow">
                                    {item.name}
                                </div>
                                <div className="truncate text-xs text-white/70">
                                    {metaParts || "—"}
                                    {item.size ? ` · ${item.size}` : ""}
                                </div>
                            </div>
                            <Button
                                variant="outline"
                                size="icon"
                                className={iconBtn}
                                title={t("media.prev")}
                                disabled={!hasPrev}
                                onClick={onPrev}
                            >
                                <ChevronLeft className="h-4 w-4" />
                            </Button>
                            <Button
                                variant="outline"
                                size="icon"
                                className={iconBtn}
                                title={t("media.next")}
                                disabled={!hasNext}
                                onClick={onNext}
                            >
                                <ChevronRight className="h-4 w-4" />
                            </Button>
                            {/* 删除在横屏按钮左边：远离关闭钮，降低移动端误触 */}
                            <Button
                                variant="outline"
                                size="icon"
                                className={`${iconBtn} border-red-400/40 bg-red-500/30 hover:bg-red-500/50`}
                                title={t("common.delete")}
                                onClick={() => onDelete(item.rel_path)}
                            >
                                <Trash2 className="h-4 w-4" />
                            </Button>
                            {!isImage && (
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className={iconBtn}
                                    title={rotate ? t("media.rotateBack") : t("media.rotate")}
                                    onClick={toggleRotate}
                                >
                                    {/* 手机旋转图标：与全屏 Maximize 明确区分 */}
                                    <Smartphone className="h-4 w-4 -rotate-90" />
                                </Button>
                            )}
                            {isImage && (
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className={iconBtn}
                                    title={t("media.rotate")}
                                    onClick={toggleRotate}
                                >
                                    <RotateCcw className="h-4 w-4" />
                                </Button>
                            )}
                            {!isImage && (
                                <Button
                                    variant="outline"
                                    size="icon"
                                    // 移动端不显示全屏按钮：原生 controls 自带、旋转场景下行为冲突
                                    className={`${iconBtn} hidden md:inline-flex`}
                                    title={isFullscreen ? t("media.exitFullscreen") : t("media.fullscreen")}
                                    onClick={toggleFullscreen}
                                >
                                    {isFullscreen ? (
                                        <Minimize className="h-4 w-4" />
                                    ) : (
                                        <Maximize className="h-4 w-4" />
                                    )}
                                </Button>
                            )}
                            <Button
                                variant="outline"
                                size="icon"
                                className={iconBtn}
                                title={t("common.close")}
                                onClick={() => {
                                    exitFullscreen()
                                    onClose()
                                }}
                            >
                                <ChevronDown className="h-4 w-4" />
                            </Button>
                        </>
                    )}
                    <Button
                        variant="outline"
                        size="icon"
                        className={
                            barOpen
                                ? iconBtn
                                : "h-11 w-11 shrink-0 border-white/20 bg-black/40 text-white hover:bg-black/60 md:h-8 md:w-8"
                        }
                        title={barOpen ? t("media.collapseBar") : t("media.expandBar")}
                        onClick={() => setBarOpen((o) => !o)}
                    >
                        {barOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                    </Button>
                </div>
            </div>
        </div>
    )
}
