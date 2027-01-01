export type ToastSeverity = "success" | "error" | "warning" | "info";
export type ToastItem = { id: number; message: string; severity: ToastSeverity };

let toasts: ToastItem[] = [];
let nextId = 1;
const listeners = new Set<() => void>();

function emit() {
    for (const listener of listeners) listener();
}

function push(severity: ToastSeverity, message: string) {
    const id = nextId++;
    toasts = [...toasts, { id, message, severity }];
    emit();
    window.setTimeout(() => dismiss(id), 4000);
    return id;
}

export function dismissToast(id: number) {
    toasts = toasts.filter((item) => item.id !== id);
    emit();
}

export function subscribeToasts(listener: () => void) {
    listeners.add(listener);
    return () => listeners.delete(listener);
}

export function getToasts() {
    return toasts;
}

export const toast = {
    success: (message: string) => push("success", message),
    error: (message: string) => push("error", message),
    warning: (message: string) => push("warning", message),
    info: (message: string) => push("info", message),
    dismiss: dismissToast,
};
