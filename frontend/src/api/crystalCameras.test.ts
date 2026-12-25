import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CameraResponse } from "@/lib/generated/types";

const { apiFetchMock, apiFetchBlobMock } = vi.hoisted(() => ({
    apiFetchMock: vi.fn(),
    apiFetchBlobMock: vi.fn(),
}));

vi.mock("@/lib/api", () => ({ apiFetch: apiFetchMock }));
vi.mock("@/lib/apiBlob", () => ({ apiFetchBlob: apiFetchBlobMock }));

import { crystalApi } from "./crystal";

const camera: CameraResponse = {
    id: "camera/1",
    project_id: "project-1",
    station_id: "station-1",
    name: "Line 1",
    source_type: "mp4",
    source_config_json: { path: "line-1.mp4" },
    status: "active",
    last_heartbeat_at: null,
    preview_updated_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

describe("Crystal camera API", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        apiFetchMock.mockResolvedValue(camera);
        apiFetchBlobMock.mockResolvedValue(new Blob(["jpeg"], { type: "image/jpeg" }));
    });

    it("uses the authenticated camera endpoints and source payloads", async () => {
        const signal = new AbortController().signal;
        await crystalApi.listCameras("project 1", signal);
        expect(apiFetchMock).toHaveBeenLastCalledWith("/crystal/cameras?project_id=project%201", {
            signal,
            cache: "no-store",
        });

        await crystalApi.getCamera(camera.id, signal);
        expect(apiFetchMock).toHaveBeenLastCalledWith("/crystal/cameras/camera%2F1", {
            signal,
            cache: "no-store",
        });

        await crystalApi.createCamera({
            project_id: "project-1",
            station_id: "station-1",
            name: "Line 1",
            source_type: "rtsp",
            source_config: { url: "rtsp://camera.local/live" },
        });
        expect(apiFetchMock).toHaveBeenLastCalledWith("/crystal/cameras", {
            method: "POST",
            body: JSON.stringify({
                project_id: "project-1",
                station_id: "station-1",
                name: "Line 1",
                source_type: "rtsp",
                source_config: { url: "rtsp://camera.local/live" },
            }),
        });

        await crystalApi.updateCamera(camera.id, { name: "Line 1 updated", status: "inactive" });
        expect(apiFetchMock).toHaveBeenLastCalledWith("/crystal/cameras/camera%2F1", {
            method: "PATCH",
            body: JSON.stringify({ name: "Line 1 updated", status: "inactive" }),
        });

        await crystalApi.deleteCamera(camera.id);
        expect(apiFetchMock).toHaveBeenLastCalledWith("/crystal/cameras/camera%2F1", {
            method: "DELETE",
        });
    });

    it("polls health as JSON and preview as an authenticated JPEG blob", async () => {
        const signal = new AbortController().signal;
        await crystalApi.getCameraHealth(camera.id, signal);
        expect(apiFetchMock).toHaveBeenLastCalledWith("/crystal/cameras/camera%2F1/health", {
            signal,
            cache: "no-store",
        });

        const preview = await crystalApi.getCameraPreview(camera.id, signal);
        expect(preview.type).toBe("image/jpeg");
        expect(apiFetchBlobMock).toHaveBeenLastCalledWith("/crystal/cameras/camera%2F1/preview", {
            signal,
            cache: "no-store",
        });
    });
});
