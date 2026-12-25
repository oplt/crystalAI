import type { CrystalCamera, CrystalCameraSourceType } from "@/api/crystal";

export const CAMERA_POLL_INTERVAL_MS = 5000;

export type CameraSourceDraft = {
    path?: unknown;
    device?: unknown;
    url?: unknown;
};

export type CameraFormDraft = {
    name: string;
    stationId: string;
    sourceType: CrystalCameraSourceType;
    path: string;
    device: string;
    url: string;
};

export function emptyCameraDraft(): CameraFormDraft {
    return { name: "", stationId: "", sourceType: "mp4", path: "", device: "", url: "" };
}

function text(value: unknown): string {
    return typeof value === "string" || typeof value === "number" ? String(value).trim() : "";
}

function configText(value: unknown): string {
    return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

export function cameraDraftFromCamera(camera?: CrystalCamera): CameraFormDraft {
    if (!camera) return emptyCameraDraft();
    const config = camera.source_config_json;
    return {
        name: camera.name,
        stationId: camera.station_id,
        sourceType: camera.source_type,
        path: configText(config.path),
        device: configText(config.device),
        url: configText(config.url),
    };
}

function parseMp4(draft: CameraSourceDraft): Record<string, unknown> {
    const path = text(draft.path);
    if (!path) throw new Error("MP4 path is required.");
    return { path };
}

function parseUsb(draft: CameraSourceDraft): Record<string, unknown> {
    const device = text(draft.device);
    if (!device) throw new Error("USB device is required.");
    const numericDevice = Number(device);
    return {
        device:
            Number.isInteger(numericDevice) && numericDevice >= 0 && String(numericDevice) === device
                ? numericDevice
                : device,
    };
}

function parseRtsp(draft: CameraSourceDraft): Record<string, unknown> {
    const url = text(draft.url);
    if (!url) throw new Error("RTSP URL is required.");
    let parsed: URL;
    try {
        parsed = new URL(url);
    } catch {
        throw new Error("RTSP URL must be a valid URL.");
    }
    if ((parsed.protocol !== "rtsp:" && parsed.protocol !== "rtsps:") || !parsed.hostname) {
        throw new Error("RTSP URL must use rtsp:// or rtsps://.");
    }
    return { url };
}

/** Convert the browser's source fields to the standalone runtime contract. */
export function parseCameraSource(
    sourceType: CrystalCameraSourceType,
    draft: CameraSourceDraft,
): Record<string, unknown> {
    if (sourceType === "mp4") return parseMp4(draft);
    if (sourceType === "usb") return parseUsb(draft);
    return parseRtsp(draft);
}

/** Inactive cameras are intentionally parked; all other states need recovery updates. */
export function cameraPollInterval(status: string | null | undefined): number | false {
    return status?.toLowerCase() === "inactive" ? false : CAMERA_POLL_INTERVAL_MS;
}
