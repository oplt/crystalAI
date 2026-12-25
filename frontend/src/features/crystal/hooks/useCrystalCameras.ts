import { useQuery } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { CAMERA_POLL_INTERVAL_MS, cameraPollInterval } from "../cameraUtils";

export function useCrystalCameras(projectId: string) {
    return useQuery({
        queryKey: queryKeys.crystal.cameras(projectId || undefined),
        queryFn: ({ signal }) => crystalApi.listCameras(projectId || undefined, signal),
        enabled: Boolean(projectId),
        refetchInterval: CAMERA_POLL_INTERVAL_MS,
        refetchIntervalInBackground: false,
    });
}

export function useCameraStations(projectId: string) {
    return useQuery({
        queryKey: queryKeys.crystal.stations(projectId || undefined),
        queryFn: ({ signal }) => crystalApi.listStations(projectId || undefined, signal),
        enabled: Boolean(projectId),
    });
}

export function useCrystalCamera(cameraId: string) {
    return useQuery({
        // The live route contains only a camera ID. Its project is resolved by
        // the authenticated response before dependent queries are enabled.
        queryKey: queryKeys.crystal.camera(undefined, cameraId),
        queryFn: ({ signal }) => crystalApi.getCamera(cameraId, signal),
        enabled: Boolean(cameraId),
        refetchInterval: (query) =>
            query.state.status === "error" ? false : cameraPollInterval(query.state.data?.status),
        refetchIntervalInBackground: false,
    });
}

export function useCrystalCameraHealth(
    projectId: string | undefined,
    cameraId: string,
    enabled: boolean,
    status?: string,
) {
    return useQuery({
        queryKey: queryKeys.crystal.cameraHealth(projectId, cameraId),
        queryFn: ({ signal }) => crystalApi.getCameraHealth(cameraId, signal),
        enabled: enabled && Boolean(projectId && cameraId),
        refetchInterval: (query) =>
            query.state.status === "error" ? false : cameraPollInterval(status ?? query.state.data?.status),
        refetchIntervalInBackground: false,
    });
}

export function useCrystalCameraPreview(
    projectId: string | undefined,
    cameraId: string,
    enabled: boolean,
    status: string | undefined,
) {
    return useQuery({
        queryKey: queryKeys.crystal.cameraPreview(projectId, cameraId),
        queryFn: ({ signal }) => crystalApi.getCameraPreview(cameraId, signal),
        enabled: enabled && Boolean(projectId && cameraId),
        refetchInterval: (query) => (query.state.status === "error" ? false : cameraPollInterval(status)),
        refetchIntervalInBackground: false,
    });
}
