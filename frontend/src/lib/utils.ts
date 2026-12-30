import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
    return twMerge(clsx(inputs))
}

export function fmtBytes(bytes: number): string {
    const units = ["KB", "MB", "GB", "TB"]
    if (bytes < 1024) return `${bytes} B`
    let size = bytes / 1024
    for (const unit of units) {
        if (size < 1024 || unit === "TB") return `${size.toFixed(1)} ${unit}`
        size /= 1024
    }
    return `${size.toFixed(1)} TB`
}
