import type { InspectionStatusResponse } from "@/lib/generated/types";

export type InspectionSummary = {
    total: number;
    passed: number;
    failed: number;
    review: number;
    errors: number;
    active: number;
    averageInferenceMs: number | null;
};

export function formatLatency(milliseconds: number | null | undefined): string {
    if (milliseconds == null || !Number.isFinite(milliseconds) || milliseconds < 0) return "—";
    if (milliseconds < 1000) return `${Number(milliseconds.toFixed(1))} ms`;
    return `${(milliseconds / 1000).toFixed(1)} s`;
}

export function summarizeInspections(inspections: readonly InspectionStatusResponse[]): InspectionSummary {
    const latencies = inspections
        .map((inspection) => inspection.inference_latency_ms)
        .filter((latency): latency is number => latency != null && Number.isFinite(latency) && latency >= 0);
    return {
        total: inspections.length,
        passed: inspections.filter((inspection) => inspection.decision === "PASS").length,
        failed: inspections.filter((inspection) => inspection.decision === "FAIL").length,
        review: inspections.filter((inspection) => inspection.decision === "REVIEW").length,
        errors: inspections.filter((inspection) => inspection.decision === "ERROR").length,
        active: inspections.filter((inspection) => inspection.status === "QUEUED" || inspection.status === "RUNNING")
            .length,
        averageInferenceMs: latencies.length
            ? latencies.reduce((total, latency) => total + latency, 0) / latencies.length
            : null,
    };
}
