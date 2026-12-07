"use client"

import { useEffect, useState } from "react"
import { createPortal } from "react-dom"
import { Toaster as Sonner } from "sonner"

type ToasterProps = React.ComponentProps<typeof Sonner>

const Toaster = ({ ...props }: ToasterProps) => {
    const theme = document.documentElement.classList.contains("dark") ? "dark" : "light"
    const [host] = useState(() => {
        const element = document.createElement("div")
        element.className = "contents"
        return element
    })

    useEffect(() => {
        // 提示容器跟着全屏元素走：全屏时只有全屏元素内部的节点会被渲染，
        // 挂在 body 上的提示会整层看不见；切进/切出全屏时搬家，在显示的提示不会断。
        const moveHost = () => {
            const fullscreen = document.fullscreenElement
            const target = fullscreen?.hasAttribute("data-fullscreen-toasts") ? fullscreen : document.body
            if (host.parentElement !== target) target.appendChild(host)
        }
        moveHost()
        document.addEventListener("fullscreenchange", moveHost)
        return () => {
            document.removeEventListener("fullscreenchange", moveHost)
            host.remove()
        }
    }, [host])

    return createPortal(
        <Sonner
            theme={theme as ToasterProps["theme"]}
            className="toaster group"
            toastOptions={{
                classNames: {
                    toast:
                        "group toast group-[.toaster]:bg-background group-[.toaster]:text-foreground group-[.toaster]:border-border group-[.toaster]:shadow-lg",
                    description: "group-[.toast]:text-muted-foreground",
                    actionButton:
                        "group-[.toast]:bg-primary group-[.toast]:text-primary-foreground",
                    cancelButton:
                        "group-[.toast]:bg-muted group-[.toast]:text-muted-foreground",
                },
            }}
            {...props}
        />,
        host,
    )
}

export { Toaster }
