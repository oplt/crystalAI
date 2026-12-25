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
    InspectionStatusResponse,
} from "@/lib/generated/types";

export type CrystalOverview = CrystalOverviewResponse;
export type CrystalProject = CrystalOverview["projects"][number];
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

export type CrystalInspectionRuleType =
    "object_presence" | "object_absence" | "object_count" | "confidence_threshold" | "max_defects"
    | "anomaly_threshold" | "mask_area_limit" | "dimension_tolerance" | "text_validation";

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
    projectId: string;
    modelVersionId: string;
    file: File;
    rules: CrystalInspectionRule[];
    idempotencyKey?: string;
}

export interface CrystalInspectionHistoryOptions {
    projectId?: string;
    status?: string;
    decision?: string;
    limit?: number;
    offset?: number;
}

export interface CrystalStation {
    id: string;
    project_id: string;
    name: string;
    description: string | null;
    location: string | null;
    status: "active" | "inactive" | "maintenance";
    config_json: Record<string, unknown>;
}

export interface CrystalRecipe {
    id: string;
    project_id: string;
    name: string;
    description: string | null;
    status: "draft" | "published" | "archived";
}

export interface CrystalRecipeVersion {
    id: string;
    recipe_id: string;
    version: string;
    model_version_id: string;
    preprocessing_json: Record<string, unknown>;
    regions_of_interest_json: Record<string, unknown>[];
    rules_json: CrystalInspectionRule[];
    timeout_settings_json: Record<string, unknown>;
    evidence_retention_json: Record<string, unknown>;
    status: "draft" | "published";
    checksum: string;
}

export interface CrystalDeployment {
    id: string;
    project_id: string;
    station_id: string;
    recipe_version_id: string;
    previous_recipe_version_id: string | null;
    status: "active" | "inactive" | "rolled_back";
}

export interface CrystalDataset {
    id: string;
    project_id: string;
    name: string;
    description: string | null;
}

export interface CrystalDatasetClass {
    id: string;
    dataset_id: string;
    class_id: number;
    name: string;
    color: string | null;
}

export interface CrystalDatasetVersion {
    id: string;
    dataset_id: string;
    version: string;
    status: "draft" | "validating" | "validated" | "published" | "rejected";
    manifest_json: Record<string, unknown>;
    checksum: string;
    validation_error: string | null;
    train_count: number;
    validation_count: number;
    test_count: number;
}

export interface CrystalTrainingJob {
    id: string;
    project_id: string;
    dataset_version_id: string;
    model_id: string | null;
    model_version_id: string | null;
    name: string;
    provider: "local" | "external";
    status: "queued" | "running" | "completed" | "failed" | "cancelled";
    config_json: Record<string, unknown>;
    progress: number;
    current_epoch: number;
    total_epochs: number;
    metrics_json: Record<string, unknown>;
    logs_json: string[];
    portable_export_json: Record<string, unknown>;
    export_storage_key: string | null;
    export_checksum: string | null;
    cancel_requested: boolean;
}

export interface CrystalIndustrialIntegration {
    id: string;
    project_id: string;
    station_id: string | null;
    name: string;
    protocol: "opcua" | "mqtt" | "webhook";
    endpoint: string;
    node_mappings_json: Record<string, string>;
    handshake_json: Record<string, unknown>;
    timeout_settings_json: Record<string, unknown>;
    status: "disconnected" | "connecting" | "connected" | "degraded" | "error";
    last_heartbeat_at: string | null;
    last_tested_at: string | null;
    last_error: string | null;
}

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
    if (options.projectId) search.set("project_id", options.projectId);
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
        apiFetch<CrystalIndustrialIntegration[]>(`/crystal/industrial-integrations${query(projectId)}`, { signal, cache: "no-store" }),
    createIndustrialIntegration: (payload: Record<string, unknown>) =>
        apiFetch<CrystalIndustrialIntegration>("/crystal/industrial-integrations", { method: "POST", body: JSON.stringify(payload) }),
    updateIndustrialIntegration: (integrationId: string, payload: Record<string, unknown>) =>
        apiFetch<CrystalIndustrialIntegration>(`/crystal/industrial-integrations/${encodeURIComponent(integrationId)}`, { method: "PATCH", body: JSON.stringify(payload) }),
    testIndustrialIntegration: (integrationId: string) =>
        apiFetch<CrystalIndustrialIntegration>(`/crystal/industrial-integrations/${encodeURIComponent(integrationId)}/test`, { method: "POST" }),
    heartbeatIndustrialIntegration: (integrationId: string) =>
        apiFetch<CrystalIndustrialIntegration>(`/crystal/industrial-integrations/${encodeURIComponent(integrationId)}/heartbeat`, { method: "POST" }),
    listDatasets: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalDataset[]>(`/crystal/datasets${query(projectId)}`, { signal, cache: "no-store" }),
    createDataset: (payload: { project_id: string; name: string; description?: string | null; license?: Record<string, unknown> }) =>
        apiFetch<CrystalDataset>("/crystal/datasets", { method: "POST", body: JSON.stringify(payload) }),
    listDatasetClasses: (datasetId: string, signal?: AbortSignal) =>
        apiFetch<CrystalDatasetClass[]>(`/crystal/datasets/${encodeURIComponent(datasetId)}/classes`, { signal, cache: "no-store" }),
    createDatasetClass: (datasetId: string, payload: { class_id: number; name: string; color?: string | null }) =>
        apiFetch<CrystalDatasetClass>(`/crystal/datasets/${encodeURIComponent(datasetId)}/classes`, { method: "POST", body: JSON.stringify(payload) }),
    listDatasetVersions: (datasetId: string, signal?: AbortSignal) =>
        apiFetch<CrystalDatasetVersion[]>(`/crystal/datasets/${encodeURIComponent(datasetId)}/versions`, { signal, cache: "no-store" }),
    createDatasetVersion: (datasetId: string, payload: Record<string, unknown>) =>
        apiFetch<CrystalDatasetVersion>(`/crystal/datasets/${encodeURIComponent(datasetId)}/versions`, { method: "POST", body: JSON.stringify(payload) }),
    publishDatasetVersion: (versionId: string) =>
        apiFetch<CrystalDatasetVersion>(`/crystal/dataset-versions/${encodeURIComponent(versionId)}/publish`, { method: "POST" }),
    listTrainingJobs: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalTrainingJob[]>(`/crystal/training/jobs${query(projectId)}`, { signal, cache: "no-store" }),
    createTrainingJob: (payload: Record<string, unknown>) =>
        apiFetch<CrystalTrainingJob>("/crystal/training/jobs", { method: "POST", body: JSON.stringify(payload) }),
    getTrainingJob: (jobId: string, signal?: AbortSignal) =>
        apiFetch<CrystalTrainingJob>(`/crystal/training/jobs/${encodeURIComponent(jobId)}`, { signal, cache: "no-store" }),
    exportTrainingJob: (jobId: string, signal?: AbortSignal) =>
        apiFetch<{ job_id: string; dataset_version_id: string; portable_export: Record<string, unknown>; metrics: Record<string, unknown> }>(
            `/crystal/training/jobs/${encodeURIComponent(jobId)}/export`,
            { signal, cache: "no-store" },
        ),
    cancelTrainingJob: (jobId: string) =>
        apiFetch<CrystalTrainingJob>(`/crystal/training/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),
    listStations: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalStation[]>(`/crystal/stations${query(projectId)}`, { signal, cache: "no-store" }),
    createStation: (payload: { project_id: string; name: string; description?: string | null; location?: string | null; status?: string; config?: Record<string, unknown> }) =>
        apiFetch<CrystalStation>("/crystal/stations", { method: "POST", body: JSON.stringify(payload) }),
    updateStation: (stationId: string, payload: Record<string, unknown>) =>
        apiFetch<CrystalStation>(`/crystal/stations/${encodeURIComponent(stationId)}`, { method: "PATCH", body: JSON.stringify(payload) }),
    deleteStation: (stationId: string) =>
        apiFetch<void>(`/crystal/stations/${encodeURIComponent(stationId)}`, { method: "DELETE" }),
    listRecipes: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalRecipe[]>(`/crystal/recipes${query(projectId)}`, { signal, cache: "no-store" }),
    createRecipe: (payload: { project_id: string; name: string; description?: string | null }) =>
        apiFetch<CrystalRecipe>("/crystal/recipes", { method: "POST", body: JSON.stringify(payload) }),
    listRecipeVersions: (recipeId: string, signal?: AbortSignal) =>
        apiFetch<CrystalRecipeVersion[]>(`/crystal/recipes/${encodeURIComponent(recipeId)}/versions`, { signal, cache: "no-store" }),
    createRecipeVersion: (recipeId: string, payload: Record<string, unknown>) =>
        apiFetch<CrystalRecipeVersion>(`/crystal/recipes/${encodeURIComponent(recipeId)}/versions`, { method: "POST", body: JSON.stringify(payload) }),
    publishRecipeVersion: (versionId: string) =>
        apiFetch<CrystalRecipeVersion>(`/crystal/recipe-versions/${encodeURIComponent(versionId)}/publish`, { method: "POST" }),
    testRecipeVersion: (versionId: string, projectId: string, file: File) => {
        const formData = new FormData();
        formData.append("project_id", projectId);
        formData.append("file", file);
        return apiFetch<CrystalInspectionStatus>(`/crystal/recipe-versions/${encodeURIComponent(versionId)}/test`, { method: "POST", body: formData });
    },
    listDeployments: (projectId?: string, signal?: AbortSignal) =>
        apiFetch<CrystalDeployment[]>(`/crystal/deployments${query(projectId)}`, { signal, cache: "no-store" }),
    activateDeployment: (payload: { project_id: string; station_id: string; recipe_version_id: string }) =>
        apiFetch<CrystalDeployment>("/crystal/deployments", { method: "POST", body: JSON.stringify(payload) }),
    rollbackDeployment: (deploymentId: string) =>
        apiFetch<CrystalDeployment>(`/crystal/deployments/${encodeURIComponent(deploymentId)}/rollback`, { method: "POST" }),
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
        formData.append("project_id", input.projectId);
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
