import { useQuery } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { ApiError } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import { CAMERA_POLL_INTERVAL_MS, cameraPollInterval } from "../cameraUtils";

export function useCrystalCameras(enabled = true) {
    return useQuery({
        queryKey: queryKeys.crystal.camerasAll,
        queryFn: ({ signal }) => crystalApi.listCameras(signal),
        enabled,
        refetchInterval: (query) => {
            const error = query.state.error;
            return error instanceof ApiError && [401, 403, 404].includes(error.status)
                ? false
                : CAMERA_POLL_INTERVAL_MS;
        },
        refetchIntervalInBackground: false,
    });
}

export function useCameraStations() {
    return useQuery({
        queryKey: queryKeys.crystal.stations(),
        queryFn: ({ signal }) => crystalApi.listStations(signal),
        enabled: true,
    });
}

export function useCrystalCamera(cameraId: string) {
    return useQuery({
        queryKey: queryKeys.crystal.camera(cameraId),
        queryFn: ({ signal }) => crystalApi.getCamera(cameraId, signal),
        enabled: Boolean(cameraId),
        refetchInterval: (query) =>
            query.state.status === "error" ? false : cameraPollInterval(query.state.data?.status),
        refetchIntervalInBackground: false,
    });
}

export function useCrystalCameraHealth(cameraId: string, enabled: boolean, status?: string) {
    return useQuery({
        queryKey: queryKeys.crystal.cameraHealth(cameraId),
        queryFn: ({ signal }) => crystalApi.getCameraHealth(cameraId, signal),
        enabled: enabled && Boolean(cameraId),
        refetchInterval: (query) =>
            query.state.status === "error" ? false : cameraPollInterval(status ?? query.state.data?.status),
        refetchIntervalInBackground: false,
    });
}

export function useCrystalCameraPreview(cameraId: string, previewUpdatedAt: string | null | undefined, enabled = true) {
    return useQuery({
        queryKey: [...queryKeys.crystal.cameraPreview(cameraId), previewUpdatedAt],
        queryFn: ({ signal }) => crystalApi.getCameraPreview(cameraId, signal),
        enabled: enabled && Boolean(previewUpdatedAt && cameraId),
        staleTime: Infinity,
        gcTime: 0,
    });
}
