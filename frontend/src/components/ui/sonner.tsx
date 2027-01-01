import { useSyncExternalStore } from "react";
import { CircleCheckIcon, InfoIcon, TriangleAlertIcon, OctagonXIcon } from "lucide-react";
import { dismissToast, getToasts, subscribeToasts, type ToastSeverity } from "@/lib/toast";

const icons: Record<ToastSeverity, typeof InfoIcon> = {
    success: CircleCheckIcon,
    info: InfoIcon,
    warning: TriangleAlertIcon,
    error: OctagonXIcon,
};

export function Toaster(_props: { theme?: string; position?: string }) {
    const toasts = useSyncExternalStore(subscribeToasts, getToasts, getToasts);
    return (
        <div
            className="toaster fixed bottom-4 left-1/2 z-(--z-toast) flex w-[min(24rem,calc(100vw-2rem))] -translate-x-1/2 flex-col gap-2"
            role="region"
            aria-label="Notifications"
        >
            {toasts.map((item) => {
                const Icon = icons[item.severity];
                return (
                    <div
                        key={item.id}
                        role={item.severity === "error" ? "alert" : "status"}
                        className="flex items-start gap-2 rounded-md border border-border bg-popover px-3 py-2 text-sm text-popover-foreground shadow-overlay"
                    >
                        <Icon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                        <span className="min-w-0 flex-1 break-words">{item.message}</span>
                        <button
                            type="button"
                            className="text-xs text-muted-foreground underline underline-offset-2"
                            onClick={() => dismissToast(item.id)}
                        >
                            Dismiss
                        </button>
                    </div>
                );
            })}
        </div>
    );
}
