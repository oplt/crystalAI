import { apiFetch } from "@/lib/api";
import { apiFetchBlob } from "@/lib/apiBlob";
import { crystalCameraApi } from "./crystalCameras";
import type {
    CrystalModelCreate,
    CrystalModelDetailResponse,
    CrystalModelResponse,
    CrystalModelVersionResponse,
    CrystalOverviewResponse,
    InspectionDecision,
    InspectionHistoryResponse,
    InspectionResultResponse,
    InspectionRuleSchema,
    InspectionStatusResponse,
} from "@/lib/generated/types";

export type CrystalOverview = CrystalOverviewResponse;
export type CrystalModule = CrystalOverview["modules"][number];
export type CrystalModel = CrystalModelResponse;
export type CrystalModelVersion = CrystalModelVersionResponse;
export type CrystalModelDetail = Omit<CrystalModelDetailResponse, "versions"> & {
    versions: CrystalModelVersion[];
};
export type CrystalModelCreateInput = CrystalModelCreate;
export type CrystalInspectionStatus = InspectionStatusResponse;
export type CrystalInspectionResult = InspectionResultResponse;
export type CrystalInspectionHistory = InspectionHistoryResponse;
export type CrystalInspectionDecision = InspectionDecision;
export type {
    CrystalCamera,
    CrystalCameraHealth,
    CrystalCameraSourceType,
    CrystalCameraStatus,
    CrystalCameraCreateInput,
    CrystalCameraUpdateInput,
    CrystalRuntimeEventResult,
} from "./crystalCameras";

export type CrystalInspectionRuleType = InspectionRuleSchema["rule_type"];

export interface CrystalInspectionRule {
    rule_type: CrystalInspectionRuleType;
    label?: string | null;
    min_confidence?: number;
    expected_count?: number | null;
    max_count?: number | null;
    decision_on_fail?: "FAIL" | "REVIEW";
    max_anomaly_score?: number;
    max_mask_area_px?: number;
    measurement_name?: string | null;
    nominal?: number;
    tolerance?: number;
    expected_text?: string | null;
    text_pattern?: string | null;
}

export interface CrystalInspectionCreateInput {
    modelVersionId: string;
    file: File;
    rules: CrystalInspectionRule[];
    idempotencyKey?: string;
}

export interface CrystalInspectionHistoryOptions {
    status?: string;
    decision?: string;
    limit?: number;
    offset?: number;
}

export type CrystalStation = import("@/lib/generated/types").StationResponse;
export type CrystalRecipe = import("@/lib/generated/types").RecipeResponse;
export type CrystalRecipeVersion = import("@/lib/generated/types").RecipeVersionResponse;
export type CrystalDeployment = import("@/lib/generated/types").DeploymentResponse;
export type CrystalDataset = import("@/lib/generated/types").DatasetResponse;
export type CrystalDatasetClass = import("@/lib/generated/types").DatasetClassResponse;
export type CrystalDatasetVersion = import("@/lib/generated/types").DatasetVersionResponse;
export type CrystalTrainingJob = import("@/lib/generated/types").TrainingJobResponse;
export type CrystalIndustrialIntegration = import("@/lib/generated/types").IndustrialIntegrationResponse;

export interface CrystalProductionReadiness {
    status: "hardened" | "unvalidated";
    checks: Array<{ name: string; status: string; detail: string }>;
    failing: string[];
    unvalidated: string[];
}

function query(projectId?: string): string {
    if (!projectId) return "";
    return `?project_id=${encodeURIComponent(projectId)}`;
}

function historyQuery(options: CrystalInspectionHistoryOptions): string {
    const search = new URLSearchParams();
    if (options.status) search.set("status", options.status);
    if (options.decision) search.set("decision", options.decision);
    search.set("limit", String(options.limit ?? 50));
    search.set("offset", String(options.offset ?? 0));
    return `?${search.toString()}`;
}

export const crystalApi = {
    ...crystalCameraApi,
    productionReadiness: (signal?: AbortSignal) =>
        apiFetch<CrystalProductionReadiness>("/crystal/production-readiness", { signal, cache: "no-store" }),
    listIndustrialIntegrations: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalIndustrialIntegration[]>(`/crystal/industrial-integrations${query(projectId)}`, {
            signal,
            cache: "no-store",
        }),
    createIndustrialIntegration: (payload: import("@/lib/generated/types").IndustrialIntegrationCreate) =>
        apiFetch<CrystalIndustrialIntegration>("/crystal/industrial-integrations", {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    updateIndustrialIntegration: (integrationId: string, payload: Record<string, unknown>) =>
        apiFetch<CrystalIndustrialIntegration>(
            `/crystal/industrial-integrations/${encodeURIComponent(integrationId)}`,
            { method: "PATCH", body: JSON.stringify(payload) },
        ),
    testIndustrialIntegration: (integrationId: string) =>
        apiFetch<CrystalIndustrialIntegration>(
            `/crystal/industrial-integrations/${encodeURIComponent(integrationId)}/test`,
            { method: "POST" },
        ),
    heartbeatIndustrialIntegration: (integrationId: string) =>
        apiFetch<CrystalIndustrialIntegration>(
            `/crystal/industrial-integrations/${encodeURIComponent(integrationId)}/heartbeat`,
            { method: "POST" },
        ),
    listDatasets: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalDataset[]>(`/crystal/datasets${query(projectId)}`, { signal, cache: "no-store" }),
    createDataset: (payload: import("@/lib/generated/types").DatasetCreate) =>
        apiFetch<CrystalDataset>("/crystal/datasets", { method: "POST", body: JSON.stringify(payload) }),
    listDatasetClasses: (datasetId: string, signal?: AbortSignal) =>
        apiFetch<CrystalDatasetClass[]>(`/crystal/datasets/${encodeURIComponent(datasetId)}/classes`, {
            signal,
            cache: "no-store",
        }),
    createDatasetClass: (datasetId: string, payload: { class_id: number; name: string; color?: string | null }) =>
        apiFetch<CrystalDatasetClass>(`/crystal/datasets/${encodeURIComponent(datasetId)}/classes`, {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    listDatasetItems: (datasetId: string, signal?: AbortSignal) =>
        apiFetch<import("@/lib/generated/types").DatasetItemResponse[]>(
            `/crystal/datasets/${encodeURIComponent(datasetId)}/items`,
            { signal, cache: "no-store" },
        ),
    uploadDatasetItem: (datasetId: string, file: File, sequenceKey?: string) => {
        const body = new FormData();
        body.append("file", file);
        body.append("annotations", "[]");
        if (sequenceKey) body.append("sequence_key", sequenceKey);
        return apiFetch<import("@/lib/generated/types").DatasetItemResponse>(
            `/crystal/datasets/${encodeURIComponent(datasetId)}/items`,
            { method: "POST", body },
        );
    },
    listDatasetVersions: (datasetId: string, signal?: AbortSignal) =>
        apiFetch<CrystalDatasetVersion[]>(`/crystal/datasets/${encodeURIComponent(datasetId)}/versions`, {
            signal,
            cache: "no-store",
        }),
    createDatasetVersion: (datasetId: string, payload: import("@/lib/generated/types").DatasetVersionCreate) =>
        apiFetch<CrystalDatasetVersion>(`/crystal/datasets/${encodeURIComponent(datasetId)}/versions`, {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    publishDatasetVersion: (versionId: string) =>
        apiFetch<CrystalDatasetVersion>(`/crystal/dataset-versions/${encodeURIComponent(versionId)}/publish`, {
            method: "POST",
        }),
    listTrainingJobs: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalTrainingJob[]>(`/crystal/training/jobs${query(projectId)}`, { signal, cache: "no-store" }),
    createTrainingJob: (payload: Record<string, unknown>) =>
        apiFetch<CrystalTrainingJob>("/crystal/training/jobs", { method: "POST", body: JSON.stringify(payload) }),
    getTrainingJob: (jobId: string, signal?: AbortSignal) =>
        apiFetch<CrystalTrainingJob>(`/crystal/training/jobs/${encodeURIComponent(jobId)}`, {
            signal,
            cache: "no-store",
        }),
    exportTrainingJob: (jobId: string, signal?: AbortSignal) =>
        apiFetch<{
            job_id: string;
            dataset_version_id: string;
            portable_export: Record<string, unknown>;
            metrics: Record<string, unknown>;
        }>(`/crystal/training/jobs/${encodeURIComponent(jobId)}/export`, { signal, cache: "no-store" }),
    cancelTrainingJob: (jobId: string) =>
        apiFetch<CrystalTrainingJob>(`/crystal/training/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),
    listStations: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalStation[]>(`/crystal/stations${query(projectId)}`, { signal, cache: "no-store" }),
    createStation: (payload: import("@/lib/generated/types").StationCreate) =>
        apiFetch<CrystalStation>("/crystal/stations", { method: "POST", body: JSON.stringify(payload) }),
    updateStation: (stationId: string, payload: import("@/lib/generated/types").StationUpdate) =>
        apiFetch<CrystalStation>(`/crystal/stations/${encodeURIComponent(stationId)}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
        }),
    deleteStation: (stationId: string) =>
        apiFetch<void>(`/crystal/stations/${encodeURIComponent(stationId)}`, { method: "DELETE" }),
    listRecipes: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalRecipe[]>(`/crystal/recipes${query(projectId)}`, { signal, cache: "no-store" }),
    createRecipe: (payload: import("@/lib/generated/types").RecipeCreate) =>
        apiFetch<CrystalRecipe>("/crystal/recipes", { method: "POST", body: JSON.stringify(payload) }),
    listRecipeVersions: (recipeId: string, signal?: AbortSignal) =>
        apiFetch<CrystalRecipeVersion[]>(`/crystal/recipes/${encodeURIComponent(recipeId)}/versions`, {
            signal,
            cache: "no-store",
        }),
    createRecipeVersion: (recipeId: string, payload: import("@/lib/generated/types").RecipeVersionCreate) =>
        apiFetch<CrystalRecipeVersion>(`/crystal/recipes/${encodeURIComponent(recipeId)}/versions`, {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    publishRecipeVersion: (versionId: string) =>
        apiFetch<CrystalRecipeVersion>(`/crystal/recipe-versions/${encodeURIComponent(versionId)}/publish`, {
            method: "POST",
        }),
    testRecipeVersion: (versionId: string, file: File) => {
        const formData = new FormData();
        formData.append("file", file);
        return apiFetch<CrystalInspectionStatus>(`/crystal/recipe-versions/${encodeURIComponent(versionId)}/test`, {
            method: "POST",
            body: formData,
        });
    },
    listDeployments: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalDeployment[]>(`/crystal/deployments${query(projectId)}`, { signal, cache: "no-store" }),
    activateDeployment: (payload: import("@/lib/generated/types").DeploymentCreate) =>
        apiFetch<CrystalDeployment>("/crystal/deployments", { method: "POST", body: JSON.stringify(payload) }),
    rollbackDeployment: (deploymentId: string) =>
        apiFetch<CrystalDeployment>(`/crystal/deployments/${encodeURIComponent(deploymentId)}/rollback`, {
            method: "POST",
        }),
    overview: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalOverview>(`/crystal/overview${query(projectId)}`, { signal, cache: "no-store" }),
    listModels: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalModel[]>(`/crystal/models${query(projectId)}`, { signal, cache: "no-store" }),
    createModel: (payload: CrystalModelCreateInput) =>
        apiFetch<CrystalModel>("/crystal/models", {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    getModel: (modelId: string, signal?: AbortSignal) =>
        apiFetch<CrystalModelDetail>(`/crystal/models/${encodeURIComponent(modelId)}`, {
            signal,
            cache: "no-store",
        }),
    uploadModelVersion: (modelId: string, formData: FormData) =>
        apiFetch<CrystalModelVersion>(`/crystal/models/${encodeURIComponent(modelId)}/versions`, {
            method: "POST",
            body: formData,
        }),
    validateModelVersion: (versionId: string) =>
        apiFetch<CrystalModelVersion>(`/crystal/model-versions/${encodeURIComponent(versionId)}/validate`, {
            method: "POST",
        }),
    approveModelVersion: (versionId: string) =>
        apiFetch<CrystalModelVersion>(`/crystal/model-versions/${encodeURIComponent(versionId)}/approve`, {
            method: "POST",
        }),
    archiveModelVersion: (versionId: string) =>
        apiFetch<CrystalModelVersion>(`/crystal/model-versions/${encodeURIComponent(versionId)}/archive`, {
            method: "POST",
        }),
    createInspection: (input: CrystalInspectionCreateInput) => {
        const formData = new FormData();
        formData.append("model_version_id", input.modelVersionId);
        formData.append("rules", JSON.stringify(input.rules));
        if (input.idempotencyKey) formData.append("idempotency_key", input.idempotencyKey);
        formData.append("file", input.file);
        return apiFetch<CrystalInspectionStatus>("/crystal/inspections", {
            method: "POST",
            body: formData,
        });
    },
    getInspection: (inspectionId: string, signal?: AbortSignal) =>
        apiFetch<CrystalInspectionStatus>(`/crystal/inspections/${encodeURIComponent(inspectionId)}`, {
            signal,
            cache: "no-store",
        }),
    getInspectionResult: (inspectionId: string, signal?: AbortSignal) =>
        apiFetch<CrystalInspectionResult>(`/crystal/inspections/${encodeURIComponent(inspectionId)}/result`, {
            signal,
            cache: "no-store",
        }),
    getInspectionEvidence: (inspectionId: string, signal?: AbortSignal) =>
        apiFetchBlob(`/crystal/inspections/${encodeURIComponent(inspectionId)}/evidence`, {
            signal,
            cache: "no-store",
        }),
    listInspections: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalInspectionStatus[]>(`/crystal/inspections${query(projectId)}`, {
            signal,
            cache: "no-store",
        }),
    listInspectionHistory: (options: CrystalInspectionHistoryOptions = {}, signal?: AbortSignal) =>
        apiFetch<CrystalInspectionHistory>(`/crystal/inspections/history${historyQuery(options)}`, {
            signal,
            cache: "no-store",
        }),
};
