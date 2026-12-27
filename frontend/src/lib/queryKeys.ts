import type { Query, QueryClient, QueryFilters } from "@tanstack/react-query";

export type CrystalInspectionHistoryParams = {
    projectId?: string;
    status?: string;
    decision?: string;
    limit: number;
    offset: number;
    cursor?: string | null;
};

export const queryKeys = {
    auth: {
        all: ["auth"] as const,
        me: ["auth", "me"] as const,
    },
    users: {
        all: ["users"] as const,
        me: ["users", "me"] as const,
        profile: ["users", "profile"] as const,
        sessions: ["users", "sessions"] as const,
        directory: ["users", "directory"] as const,
    },
    crystal: {
        all: ["crystal"] as const,
        overview: (projectId?: string) => ["crystal", "overview", projectId ?? "all"] as const,
        stations: (projectId?: string) => ["crystal", "stations", projectId ?? "all"] as const,
        recipes: ["crystal", "recipes"] as const,
        recipeVersionsAll: ["crystal", "recipe-versions"] as const,
        recipeVersions: (id: string) => ["crystal", "recipe-versions", id] as const,
        deployments: ["crystal", "deployments"] as const,
        datasets: ["crystal", "datasets"] as const,
        datasetItems: (id: string) => ["crystal", "dataset-items", id] as const,
        datasetClasses: (id: string) => ["crystal", "dataset-classes", id] as const,
        datasetVersions: (id: string) => ["crystal", "dataset-versions", id] as const,
        training: ["crystal", "training-jobs"] as const,
        calibrations: ["crystal", "calibrations"] as const,
        industrial: ["crystal", "industrial-integrations"] as const,
        industrialDeliveries: (id: string) => ["crystal", "industrial-integrations", id, "deliveries"] as const,
        camerasAll: ["crystal", "cameras"] as const,
        cameraAll: ["crystal", "camera"] as const,
        cameras: (projectId?: string) => ["crystal", "cameras", projectId ?? "all"] as const,
        camera: (projectId: string | undefined, cameraId: string) =>
            ["crystal", "camera", projectId ?? "all", cameraId] as const,
        cameraHealth: (projectId: string | undefined, cameraId: string) =>
            ["crystal", "camera-health", projectId ?? "all", cameraId] as const,
        cameraPreview: (projectId: string | undefined, cameraId: string) =>
            ["crystal", "camera-preview", projectId ?? "all", cameraId] as const,
        modelsAll: ["crystal", "models"] as const,
        modelAll: ["crystal", "model"] as const,
        models: (projectId?: string) => ["crystal", "models", projectId ?? "all"] as const,
        model: (projectId: string | undefined, modelId: string) =>
            ["crystal", "model", projectId ?? "all", modelId] as const,
        inspectionsAll: ["crystal", "inspections"] as const,
        analyticsAll: ["crystal", "analytics"] as const,
        analyticsSummary: (params: Record<string, unknown>) => ["crystal", "analytics", params] as const,
        trackingAnalyticsSummary: (params: Record<string, unknown>) =>
            ["crystal", "tracking-analytics", params] as const,
        inspections: (projectId?: string) => ["crystal", "inspections", projectId ?? "all"] as const,
        inspectionHistoryAll: ["crystal", "inspection-history"] as const,
        inspection: (projectId: string | undefined, inspectionId: string) =>
            ["crystal", "inspection", projectId ?? "all", inspectionId] as const,
        inspectionResult: (projectId: string | undefined, inspectionId: string) =>
            ["crystal", "inspection-result", projectId ?? "all", inspectionId] as const,
        inspectionHistory: (params: CrystalInspectionHistoryParams) =>
            ["crystal", "inspection-history", params] as const,
        evidence: (inspectionId: string) => ["crystal", "evidence", inspectionId] as const,
    },
    admin: {
        all: ["admin"] as const,
        users: (page: number, search: string) => ["admin", "users", page, search] as const,
    },
    integrations: {
        all: ["integrations"] as const,
        apiKeys: ["integrations", "api-keys"] as const,
        webhooks: ["integrations", "webhooks"] as const,
    },
    mcp: {
        all: ["mcp"] as const,
        servers: (userId: string) => ["mcp", userId, "servers"] as const,
        connections: (userId: string) => ["mcp", userId, "connections"] as const,
        activity: (userId: string, connectionId: string) => ["mcp", userId, "activity", connectionId] as const,
    },
    settings: {
        config: ["settings", "config"] as const,
    },
    observability: {
        links: ["observability", "links"] as const,
        status: ["observability", "status"] as const,
        developmentServices: ["observability", "development-services"] as const,
        developmentWorkers: ["observability", "development-workers"] as const,
    },
} as const;

export async function invalidateUserIdentity(queryClient: QueryClient) {
    await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.auth.me }),
        queryClient.invalidateQueries({ queryKey: queryKeys.users.me }),
    ]);
}

const identityScopedQueries: QueryFilters = { predicate: () => true };

function isAuthSessionQuery(query: Query): boolean {
    const authKey = queryKeys.auth.me;
    return query.queryKey.length === authKey.length && authKey.every((part, index) => part === query.queryKey[index]);
}

// Sign-in publishes the new identity into auth.me. Keep that query (and its
// observer) alive while clearing the previous identity's data, otherwise the
// subsequent setQueryData creates a fresh query the mounted observer never sees.
const identityScopedQueriesExceptSession: QueryFilters = {
    predicate: (query) => !isAuthSessionQuery(query) && Boolean(identityScopedQueries.predicate?.(query)),
};

export function clearUserSessionCache(queryClient: QueryClient): Promise<void> {
    const cancellation = queryClient.cancelQueries(identityScopedQueries);
    queryClient.removeQueries(identityScopedQueries);
    queryClient.getMutationCache().clear();
    return cancellation;
}

/** Synchronous identity-transition variant used by sign-in handlers. */
export function resetUserSessionCache(queryClient: QueryClient): void {
    void queryClient.cancelQueries(identityScopedQueries);
    queryClient.removeQueries(identityScopedQueriesExceptSession);
    queryClient.getMutationCache().clear();
}
