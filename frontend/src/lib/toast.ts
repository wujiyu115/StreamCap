import { toast as sonner } from "sonner"

type Options = NonNullable<Parameters<typeof sonner.error>[1]>

/** 失败提示只留一条：连续失败（比如反复点删不掉的文件）时新的顶掉旧的，不叠成一摞。
 *  shortcut: 不同失败也互相顶掉（错误按同一个 id 复用）；真需要同时看两条错误时改成按文案区分 id。 */
export const toast = Object.assign(
    (message: string, options?: Options) => sonner(message, options),
    sonner,
    {
        error: (message: string, options?: Options) =>
            sonner.error(message, { id: "toast-error", ...options }),
    },
)
