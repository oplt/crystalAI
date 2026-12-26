import { apiFetch, type ApiRequestOptions } from "@/lib/api";
import type { ObservabilityLinks, ObservabilityStatus } from "./types";

export type DevelopmentServiceStatus = "stopped" | "starting" | "healthy" | "stopping" | "error";
export type DevelopmentService = {
    service: "prometheus" | "tempo" | "grafana";
    status: DevelopmentServiceStatus;
};
export type DevelopmentServiceList = { services: DevelopmentService[] };
export type DevelopmentWorkerStatus = "stopped" | "starting" | "healthy" | "error";
export type DevelopmentWorker = {
    profile: "general" | "maintenance" | "ai-batch" | "crystal-inference";
    status: DevelopmentWorkerStatus;
    queue_depth: number;
};
export type DevelopmentWorkerList = { workers: DevelopmentWorker[] };

export function getObservabilityLinks(options?: ApiRequestOptions): Promise<ObservabilityLinks> {
    return apiFetch("/observability/links", options);
}

export function getObservabilityStatus(options?: ApiRequestOptions): Promise<ObservabilityStatus> {
    return apiFetch("/observability/status", options);
}

export function getDevelopmentServices(options?: ApiRequestOptions): Promise<DevelopmentServiceList> {
    return apiFetch("/dev/services", options);
}

export function setDevelopmentService(
    service: DevelopmentService["service"],
    action: "start" | "stop",
    options?: ApiRequestOptions,
): Promise<DevelopmentService> {
    return apiFetch(`/dev/services/${service}/${action}`, { ...options, method: "POST" });
}

export function getDevelopmentWorkers(options?: ApiRequestOptions): Promise<DevelopmentWorkerList> {
    return apiFetch("/dev/workers", options);
}

export function setDevelopmentWorker(
    profile: DevelopmentWorker["profile"],
    action: "start" | "stop",
    options?: ApiRequestOptions,
): Promise<DevelopmentWorker> {
    return apiFetch(`/dev/workers/${profile}/${action}`, { ...options, method: "POST" });
}
