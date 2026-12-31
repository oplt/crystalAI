import { apiFetch } from "@/lib/api";
import { apiFetchBlob } from "@/lib/apiBlob";
import { crystalCameraApi } from "./crystalCameras";
import type {
    CrystalModelCreate,
    CrystalModelDetailResponse,
    CrystalModelResponse,
    CrystalModelVersionResponse,
    CrystalOverviewResponse,
    InspectionHistoryResponse,
    InspectionResultResponse,
    InspectionRuleSchema,
    InspectionStatusResponse,
} from "@/lib/generated/types";

type CrystalCapabilityState = "available" | "degraded" | "disabled" | "unvalidated";

export interface CrystalModule {
    key: CrystalOverviewResponse["modules"][number]["key"];
    providers?: CrystalOverviewResponse["modules"][number]["providers"];
    available: boolean;
    state?: CrystalCapabilityState;
    eligible_for_production?: boolean;
    reason?: string | null;
}

export type CrystalOverview = Omit<CrystalOverviewResponse, "modules"> & {
    modules: CrystalModule[];
};
export type CrystalModel = CrystalModelResponse;
export type CrystalModelVersion = CrystalModelVersionResponse;
export type CrystalModelDetail = Omit<CrystalModelDetailResponse, "versions"> & {
    versions: CrystalModelVersion[];
};
export type CrystalModelCreateInput = CrystalModelCreate;
export type CrystalInspectionStatus = InspectionStatusResponse;
export type CrystalInspectionResult = InspectionResultResponse;
export type CrystalInspectionHistory = InspectionHistoryResponse;
export type {
    CrystalCamera,
    CrystalCameraHealth,
    CrystalCameraSourceType,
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
    cursor?: string;
}

export interface CrystalAnalyticsSummaryOptions {
    stationId?: string;
    start?: string;
    end?: string;
    timezone?: string;
    bucket?: "hour" | "day";
    recentLimit?: number;
}

export interface CrystalTrackingAnalyticsOptions {
    stationId?: string;
    cameraId?: string;
    start?: string;
    end?: string;
    recentLimit?: number;
}

interface CrystalInspectionDispositionCounts {
    total: number;
    completed: number;
    passed: number;
    failed: number;
    review: number;
    error: number;
    pending: number;
}

interface CrystalYieldBucket {
    bucket_start: string;
    bucket_end: string;
    passed: number;
    failed: number;
    review: number;
    error: number;
    pending: number;
    operational_yield: number | null;
    operational_yield_pct: number | null;
}

export interface CrystalInspectionAnalyticsSummary {
    metric_name: "operational_yield";
    metric_formula: string;
    first_pass_yield_supported: false;
    window_start: string;
    window_end: string;
    timezone: string;
    bucket: "hour" | "day";
    station_id: string | null;
    counts: CrystalInspectionDispositionCounts;
    accepted_count: number;
    rejected_count: number;
    excluded_review_count: number;
    excluded_error_count: number;
    operational_yield: number | null;
    operational_yield_pct: number | null;
    average_inference_ms: number | null;
    series: CrystalYieldBucket[];
    recent_attention: CrystalInspectionStatus[];
}

export type CrystalTrackingAnalyticsSummary = import("@/lib/generated/types").TrackingAnalyticsResponse;
export type CrystalTrackingEventCount = import("@/lib/generated/types").TrackingEventCount;
export type CrystalTrackingEvent = import("@/lib/generated/types").TrackingEventItem;

export type CrystalStation = import("@/lib/generated/types").StationResponse;
export type CrystalRecipe = import("@/lib/generated/types").RecipeResponse;
export type CrystalRecipeVersion = import("@/lib/generated/types").RecipeVersionResponse;
export type CrystalDeployment = import("@/lib/generated/types").DeploymentResponse;
export type CrystalDataset = import("@/lib/generated/types").DatasetResponse;
export type CrystalDatasetClass = import("@/lib/generated/types").DatasetClassResponse;
export type CrystalDatasetVersion = import("@/lib/generated/types").DatasetVersionResponse;
export type CrystalTrainingJob = import("@/lib/generated/types").TrainingJobResponse;
export type CrystalCalibration = import("@/lib/generated/types").CalibrationRead;
export type CrystalIndustrialIntegration = import("@/lib/generated/types").IndustrialIntegrationResponse;
export type CrystalIndustrialDelivery = import("@/lib/generated/types").IndustrialDeliveryResponse;
export type CrystalRoboticsConfiguration = import("@/lib/generated/types").RoboticsConfigurationRead;
export type CrystalRoboticsJob = import("@/lib/generated/types").RoboticsJobRead;
export type CrystalRoboticsJobCreate = import("@/lib/generated/types").RoboticsJobCreate;

export interface CrystalProductionReadiness {
    status: "hardened" | "unvalidated";
    eligible_for_production?: boolean;
    checks: Array<{ name: string; status: string; detail: string; eligible_for_production?: boolean }>;
    failing: string[];
    unvalidated: string[];
}

export interface CrystalTrainingJobExport {
    job_id: string;
    dataset_version_id: string;
    portable_export: Record<string, unknown>;
    metrics: Record<string, unknown>;
    export_storage_key?: string | null;
    export_checksum?: string | null;
    download_url?: string | null;
}

export interface CrystalTrainingJobImportInput {
    jobId: string;
    file: File;
    datasetChecksum: string;
    evaluation:
        | ({ precision: number; recall: number } & { map50: number; map50_95: number })
        | { precision: number; recall: number; f1: number; accuracy: number }
        | { accuracy: number; macro_f1: number; sample_count: number }
        | { precision: number; recall: number; f1: number; iou: number };
    metadata?: object;
    modelName?: string;
    version?: string;
}

function historyQuery(options: CrystalInspectionHistoryOptions): string {
    const search = new URLSearchParams();
    if (options.status) search.set("status", options.status);
    if (options.decision) search.set("decision", options.decision);
    search.set("limit", String(options.limit ?? 50));
    if (options.cursor) {
        search.set("cursor", options.cursor);
    } else {
        search.set("offset", String(options.offset ?? 0));
    }
    return `?${search.toString()}`;
}

function analyticsQuery(options: CrystalAnalyticsSummaryOptions): string {
    const search = new URLSearchParams();
    if (options.stationId) search.set("station_id", options.stationId);
    if (options.start) search.set("start", options.start);
    if (options.end) search.set("end", options.end);
    search.set("timezone", options.timezone ?? "UTC");
    search.set("bucket", options.bucket ?? "hour");
    if (options.recentLimit != null) search.set("recent_limit", String(options.recentLimit));
    return `?${search.toString()}`;
}

function trackingAnalyticsQuery(options: CrystalTrackingAnalyticsOptions): string {
    const search = new URLSearchParams();
    if (options.stationId) search.set("station_id", options.stationId);
    if (options.cameraId) search.set("camera_id", options.cameraId);
    if (options.start) search.set("start", options.start);
    if (options.end) search.set("end", options.end);
    if (options.recentLimit != null) search.set("recent_limit", String(options.recentLimit));
    return `?${search.toString()}`;
}

export const crystalApi = {
    ...crystalCameraApi,
    productionReadiness: (signal?: AbortSignal) =>
        apiFetch<CrystalProductionReadiness>("/crystal/production-readiness", { signal, cache: "no-store" }),
    listIndustrialIntegrations: (signal?: AbortSignal) =>
        apiFetch<CrystalIndustrialIntegration[]>(`/crystal/industrial-integrations`, {
            signal,
            cache: "no-store",
        }),
    listIndustrialDeliveries: (integrationId: string, signal?: AbortSignal) =>
        apiFetch<CrystalIndustrialDelivery[]>(
            `/crystal/industrial-integrations/${encodeURIComponent(integrationId)}/deliveries`,
            { signal, cache: "no-store" },
        ),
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
    listDatasets: (signal?: AbortSignal) =>
        apiFetch<CrystalDataset[]>(`/crystal/datasets`, { signal, cache: "no-store" }),
    createDataset: (payload: import("@/lib/generated/types").DatasetCreate) =>
        apiFetch<CrystalDataset>("/crystal/datasets", { method: "POST", body: JSON.stringify(payload) }),
    deleteDataset: (datasetId: string) =>
        apiFetch<void>(`/crystal/datasets/${encodeURIComponent(datasetId)}`, { method: "DELETE" }),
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
    importNativeDataset: (
        datasetId: string,
        input: {
            file: File;
            source_format: "mvtec" | "visa" | "mot" | "coco" | "yolo" | "classification" | "segmentation";
            version: string;
            license_metadata: string;
        },
    ) => {
        const body = new FormData();
        body.append("file", input.file);
        body.append("source_format", input.source_format);
        body.append("version", input.version);
        body.append("license_metadata", input.license_metadata);
        return apiFetch<CrystalDatasetVersion>(`/crystal/datasets/${encodeURIComponent(datasetId)}/import`, {
            method: "POST",
            body,
        });
    },
    createDatasetVersion: (datasetId: string, payload: import("@/lib/generated/types").DatasetVersionCreate) =>
        apiFetch<CrystalDatasetVersion>(`/crystal/datasets/${encodeURIComponent(datasetId)}/versions`, {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    publishDatasetVersion: (versionId: string) =>
        apiFetch<CrystalDatasetVersion>(`/crystal/dataset-versions/${encodeURIComponent(versionId)}/publish`, {
            method: "POST",
        }),
    listTrainingJobs: (signal?: AbortSignal) =>
        apiFetch<CrystalTrainingJob[]>(`/crystal/training/jobs`, { signal, cache: "no-store" }),
    listEligibleCheckpoints: (datasetVersionId?: string, signal?: AbortSignal) =>
        apiFetch<import("@/lib/generated/types").EligibleCheckpointsResponse>(
            `/crystal/training/checkpoints/eligible${datasetVersionId ? `?dataset_version_id=${encodeURIComponent(datasetVersionId)}` : ""}`,
            { signal, cache: "no-store" },
        ),
    createTrainingJob: (payload: Record<string, unknown>) =>
        apiFetch<CrystalTrainingJob>("/crystal/training/jobs", { method: "POST", body: JSON.stringify(payload) }),
    getTrainingJob: (jobId: string, signal?: AbortSignal) =>
        apiFetch<CrystalTrainingJob>(`/crystal/training/jobs/${encodeURIComponent(jobId)}`, {
            signal,
            cache: "no-store",
        }),
    downloadTrainingPackage: (jobId: string) =>
        apiFetchBlob(`/crystal/training/jobs/${encodeURIComponent(jobId)}/package`),
    downloadTrainingNotebook: (jobId: string) =>
        apiFetchBlob(`/crystal/training/jobs/${encodeURIComponent(jobId)}/notebook`),
    exportTrainingJob: (jobId: string, signal?: AbortSignal) =>
        apiFetch<CrystalTrainingJobExport>(`/crystal/training/jobs/${encodeURIComponent(jobId)}/export`, {
            signal,
            cache: "no-store",
        }),
    importTrainingJob: (input: CrystalTrainingJobImportInput) => {
        const body = new FormData();
        body.append("file", input.file);
        body.append("dataset_checksum", input.datasetChecksum);
        body.append("evaluation", JSON.stringify(input.evaluation));
        if (input.metadata) body.append("metadata", JSON.stringify(input.metadata));
        if (input.modelName) body.append("model_name", input.modelName);
        if (input.version) body.append("version", input.version);
        return apiFetch<CrystalTrainingJob>(`/crystal/training/jobs/${encodeURIComponent(input.jobId)}/import`, {
            method: "POST",
            body,
        });
    },
    cancelTrainingJob: (jobId: string) =>
        apiFetch<CrystalTrainingJob>(`/crystal/training/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),
    deleteTrainingJob: (jobId: string) =>
        apiFetch<void>(`/crystal/training/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" }),
    listCalibrations: (signal?: AbortSignal) =>
        apiFetch<CrystalCalibration[]>("/crystal/calibrations?limit=100", { signal, cache: "no-store" }),
    createCalibration: (payload: import("@/lib/generated/types").CalibrationCreate) =>
        apiFetch<CrystalCalibration>("/crystal/calibrations", { method: "POST", body: JSON.stringify(payload) }),
    reviewCalibration: (id: string, payload: import("@/lib/generated/types").CalibrationApproval) =>
        apiFetch<CrystalCalibration>(`/crystal/calibrations/${encodeURIComponent(id)}/review`, {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    listStations: (signal?: AbortSignal) =>
        apiFetch<CrystalStation[]>(`/crystal/stations`, { signal, cache: "no-store" }),
    createStation: (payload: import("@/lib/generated/types").StationCreate) =>
        apiFetch<CrystalStation>("/crystal/stations", { method: "POST", body: JSON.stringify(payload) }),
    updateStation: (stationId: string, payload: import("@/lib/generated/types").StationUpdate) =>
        apiFetch<CrystalStation>(`/crystal/stations/${encodeURIComponent(stationId)}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
        }),
    deleteStation: (stationId: string) =>
        apiFetch<void>(`/crystal/stations/${encodeURIComponent(stationId)}`, { method: "DELETE" }),
    listRecipes: (signal?: AbortSignal) => apiFetch<CrystalRecipe[]>(`/crystal/recipes`, { signal, cache: "no-store" }),
    createRecipe: (payload: import("@/lib/generated/types").RecipeCreate) =>
        apiFetch<CrystalRecipe>("/crystal/recipes", { method: "POST", body: JSON.stringify(payload) }),
    deleteRecipe: (recipeId: string) =>
        apiFetch<void>(`/crystal/recipes/${encodeURIComponent(recipeId)}`, { method: "DELETE" }),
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
    listDeployments: (signal?: AbortSignal) =>
        apiFetch<CrystalDeployment[]>(`/crystal/deployments`, { signal, cache: "no-store" }),
    activateDeployment: (payload: import("@/lib/generated/types").DeploymentCreate) =>
        apiFetch<CrystalDeployment>("/crystal/deployments", { method: "POST", body: JSON.stringify(payload) }),
    rollbackDeployment: (deploymentId: string) =>
        apiFetch<CrystalDeployment>(`/crystal/deployments/${encodeURIComponent(deploymentId)}/rollback`, {
            method: "POST",
        }),
    overview: (signal?: AbortSignal) => apiFetch<CrystalOverview>(`/crystal/overview`, { signal, cache: "no-store" }),
    listModels: (signal?: AbortSignal) =>
        apiFetch<CrystalModelDetail[]>(`/crystal/models`, { signal, cache: "no-store" }),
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
    deleteModel: (modelId: string) =>
        apiFetch<void>(`/crystal/models/${encodeURIComponent(modelId)}`, {
            method: "DELETE",
        }),
    deleteModelVersion: (versionId: string) =>
        apiFetch<void>(`/crystal/model-versions/${encodeURIComponent(versionId)}`, {
            method: "DELETE",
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
    deleteInspection: (inspectionId: string) =>
        apiFetch<void>(`/crystal/inspections/${encodeURIComponent(inspectionId)}`, { method: "DELETE" }),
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
    listInspections: (signal?: AbortSignal) =>
        apiFetch<CrystalInspectionStatus[]>(`/crystal/inspections`, {
            signal,
            cache: "no-store",
        }),
    listInspectionHistory: (options: CrystalInspectionHistoryOptions = {}, signal?: AbortSignal) =>
        apiFetch<CrystalInspectionHistory>(`/crystal/inspections/history${historyQuery(options)}`, {
            signal,
            cache: "no-store",
        }),
    analyticsSummary: (options: CrystalAnalyticsSummaryOptions = {}, signal?: AbortSignal) =>
        apiFetch<CrystalInspectionAnalyticsSummary>(`/crystal/analytics/summary${analyticsQuery(options)}`, {
            signal,
            cache: "no-store",
        }),
    trackingAnalyticsSummary: (options: CrystalTrackingAnalyticsOptions = {}, signal?: AbortSignal) =>
        apiFetch<CrystalTrackingAnalyticsSummary>(
            `/crystal/analytics/tracking-summary${trackingAnalyticsQuery(options)}`,
            { signal, cache: "no-store" },
        ),
    listRoboticsConfigurations: (signal?: AbortSignal) =>
        apiFetch<CrystalRoboticsConfiguration[]>("/crystal/robotics/configurations", {
            signal,
            cache: "no-store",
        }),
    listRoboticsJobs: (signal?: AbortSignal) =>
        apiFetch<CrystalRoboticsJob[]>("/crystal/robotics/jobs?limit=100", {
            signal,
            cache: "no-store",
        }),
    createRoboticsJob: (payload: CrystalRoboticsJobCreate) =>
        apiFetch<CrystalRoboticsJob>("/crystal/robotics/jobs", {
            method: "POST",
            body: JSON.stringify(payload),
        }),
    cancelRoboticsJob: (jobId: string) =>
        apiFetch<CrystalRoboticsJob>(`/crystal/robotics/jobs/${encodeURIComponent(jobId)}/cancel`, {
            method: "POST",
        }),
    getRoboticsJob: (jobId: string, signal?: AbortSignal) =>
        apiFetch<CrystalRoboticsJob>(`/crystal/robotics/jobs/${encodeURIComponent(jobId)}`, {
            signal,
            cache: "no-store",
        }),
    getRoboticsJobResult: (
        jobId: string,
        signal?: AbortSignal,
    ): Promise<import("@/lib/generated/types").RoboticsResultRead> =>
        apiFetch(`/crystal/robotics/jobs/${encodeURIComponent(jobId)}/result`, {
            signal,
            cache: "no-store",
        }),
};
