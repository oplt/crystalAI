import { useEffect, useState, type PropsWithChildren } from "react";
import type { CrystalCamera } from "@/api/crystal";
import { CameraStreamPool } from "./cameraStreamPool";
import { CameraStreamPoolContext } from "./cameraStreamPoolContext";
import { useCrystalCameras } from "./hooks/useCrystalCameras";
import { useCrystalCameraStream } from "./hooks/useCrystalCameraStream";

function SavedCameraConnection({ camera }: { camera: CrystalCamera }) {
    const sourceKey = `${camera.source_type}:${JSON.stringify(camera.source_config_json)}`;
    useCrystalCameraStream(camera.id, true, sourceKey);
    return null;
}

/** Keep saved camera connections alive across authenticated application pages. */
export function CameraConnectionsProvider({ children, enabled }: PropsWithChildren<{ enabled: boolean }>) {
    const [pool] = useState(() => new CameraStreamPool());
    const cameras = useCrystalCameras(enabled);

    useEffect(() => {
        const visibility = () => pool.setSuspended(document.visibilityState === "hidden");
        visibility();
        document.addEventListener("visibilitychange", visibility);
        return () => {
            document.removeEventListener("visibilitychange", visibility);
            pool.dispose();
        };
    }, [pool]);

    const savedCameras = enabled && !cameras.isError ? (cameras.data ?? []) : [];
    return (
        <CameraStreamPoolContext.Provider value={pool}>
            {savedCameras
                .filter((camera) => camera.status !== "inactive")
                .map((camera) => (
                    <SavedCameraConnection key={camera.id} camera={camera} />
                ))}
            {children}
        </CameraStreamPoolContext.Provider>
    );
}
