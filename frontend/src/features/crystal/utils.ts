import { ApiError } from "@/lib/api";
import { getQueryErrorMessage } from "@/lib/queryErrors";

let inspectionIdempotencyFallback = 0;

export function newInspectionIdempotencyKey(): string {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
    inspectionIdempotencyFallback += 1;
    return `inspection-${Date.now()}-${inspectionIdempotencyFallback}`;
}

export function crystalErrorPresentation(error: unknown, fallbackTitle: string, fallbackDescription: string) {
    if (error instanceof ApiError && error.status === 403) {
        return {
            title: "Permission denied",
            description: "You do not have permission to access this Crystal workspace or inspection.",
        };
    }
    if (error instanceof ApiError && error.status === 401) {
        return {
            title: "Sign-in required",
            description: "Your session is no longer authorized. Sign in again to continue.",
        };
    }
    return { title: fallbackTitle, description: getQueryErrorMessage(error, fallbackDescription) };
}
