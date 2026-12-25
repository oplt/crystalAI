import { useQuery } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { CAMERA_POLL_INTERVAL_MS, cameraPollInterval } from "../cameraUtils";

export function useCrystalCameras() {
    return useQuery({
        queryKey: queryKeys.crystal.camerasAll,
        queryFn: ({ signal }) => crystalApi.listCameras(undefined, signal),
        enabled: true,
        refetchInterval: CAMERA_POLL_INTERVAL_MS,
        refetchIntervalInBackground: false,
    });
}

export function useCameraStations() {
    return useQuery({
        queryKey: queryKeys.crystal.stations(),
        queryFn: ({ signal }) => crystalApi.listStations(undefined, signal),
        enabled: true,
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
    cameraId: string,
    enabled: boolean,
    status?: string,
) {
    return useQuery({
        queryKey: queryKeys.crystal.cameraHealth(undefined, cameraId),
        queryFn: ({ signal }) => crystalApi.getCameraHealth(cameraId, signal),
        enabled: enabled && Boolean(cameraId),
        refetchInterval: (query) =>
            query.state.status === "error" ? false : cameraPollInterval(status ?? query.state.data?.status),
        refetchIntervalInBackground: false,
    });
}

export function useCrystalCameraPreview(
    cameraId: string,
    enabled: boolean,
    status: string | undefined,
) {
    return useQuery({
        queryKey: queryKeys.crystal.cameraPreview(undefined, cameraId),
        queryFn: ({ signal }) => crystalApi.getCameraPreview(cameraId, signal),
        enabled: enabled && Boolean(cameraId),
        refetchInterval: (query) => (query.state.status === "error" ? false : cameraPollInterval(status)),
        refetchIntervalInBackground: false,
    });
}
