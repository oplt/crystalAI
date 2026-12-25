import { apiFetch } from "@/lib/api";
import type { CrystalOverviewResponse } from "@/lib/generated/types";

export type CrystalOverview = CrystalOverviewResponse;
export type CrystalProject = CrystalOverview["projects"][number];
export type CrystalModule = CrystalOverview["modules"][number];

function query(projectId?: string): string {
    if (!projectId) return "";
    return `?project_id=${encodeURIComponent(projectId)}`;
}

export const crystalApi = {
    overview: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalOverview>(`/crystal/overview${query(projectId)}`, { signal, cache: "no-store" }),
};
