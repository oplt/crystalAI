import { apiFetch, apiFetchStream } from "@/lib/api";
import { apiFetchBlob } from "@/lib/apiBlob";
import type {
    CameraCreate,
    CameraHealthResponse,
    CameraResponse,
    CameraSourceType,
    CameraUpdate,
    RuntimeEventResult,
    RuntimeStartResponse,
} from "@/lib/generated/types";

export type CrystalCamera = CameraResponse;
export type CrystalCameraHealth = CameraHealthResponse & {
    latest_frame_number: number | null;
    latest_result: RuntimeEventResult | null;
};
export type CrystalRuntimeEventResult = RuntimeEventResult;
export type CrystalCameraSourceType = CameraSourceType;
export type CrystalCameraCreateInput = CameraCreate;
export type CrystalCameraUpdateInput = CameraUpdate;
export type CrystalRuntimeStartResponse = RuntimeStartResponse;

export const crystalCameraApi = {
    listCameras: (signal?: AbortSignal) => apiFetch<CrystalCamera[]>("/crystal/cameras", { signal, cache: "no-store" }),
    getCamera: (cameraId: string, signal?: AbortSignal) =>
        apiFetch<CrystalCamera>(`/crystal/cameras/${encodeURIComponent(cameraId)}`, {
            signal,
            cache: "no-store",
        }),
    createCamera: (payload: CrystalCameraCreateInput) =>
        apiFetch<CrystalCamera>("/crystal/cameras", { method: "POST", body: JSON.stringify(payload) }),
    updateCamera: (cameraId: string, payload: CrystalCameraUpdateInput) =>
        apiFetch<CrystalCamera>(`/crystal/cameras/${encodeURIComponent(cameraId)}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
        }),
    deleteCamera: (cameraId: string) =>
        apiFetch<void>(`/crystal/cameras/${encodeURIComponent(cameraId)}`, { method: "DELETE" }),
    getCameraHealth: (cameraId: string, signal?: AbortSignal) =>
        apiFetch<CrystalCameraHealth>(`/crystal/cameras/${encodeURIComponent(cameraId)}/health`, {
            signal,
            cache: "no-store",
        }),
    getCameraPreview: (cameraId: string, signal?: AbortSignal) =>
        apiFetchBlob(`/crystal/cameras/${encodeURIComponent(cameraId)}/preview`, {
            signal,
            cache: "no-store",
        }),
    streamCameraPreview: (cameraId: string, signal?: AbortSignal) =>
        apiFetchStream(`/crystal/cameras/${encodeURIComponent(cameraId)}/preview/stream`, {
            signal,
            cache: "no-store",
        }),
    startCameraRuntime: (cameraId: string) =>
        apiFetch<CrystalRuntimeStartResponse>(
            `/crystal/cameras/${encodeURIComponent(cameraId)}/runtime/start`,
            { method: "POST" },
        ),
};
