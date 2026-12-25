import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi, type CrystalCameraHealth } from "@/api/crystal";
import type { CameraResponse, InspectionStatusResponse } from "@/lib/generated/types";
import CrystalCameraInspectionPage from "./CrystalCameraInspectionPage";

vi.mock("@/api/crystal", () => ({
    crystalApi: {
        getCamera: vi.fn(),
        getCameraHealth: vi.fn(),
        getCameraPreview: vi.fn(),
        listInspections: vi.fn(),
        getInspectionResult: vi.fn(),
    },
}));

const camera: CameraResponse = {
    id: "camera-1",
    project_id: "project-1",
    station_id: "station-1",
    name: "Line 1",
    source_type: "mp4",
    source_config_json: { path: "line-1.mp4" },
    status: "active",
    last_heartbeat_at: "2026-01-01T00:00:00Z",
    preview_updated_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

const stationInspection: InspectionStatusResponse = {
    id: "inspection-1",
    project_id: "project-1",
    station_id: "station-1",
    model_version_id: "version-1",
    status: "COMPLETED",
    decision: "FAIL",
    created_at: "2026-01-01T00:00:00Z",
    evidence: {
        storage_key: "inspection-1.jpg",
        original_filename: "inspection-1.jpg",
        content_type: "image/jpeg",
        checksum: "checksum-1",
    },
};

const health: CrystalCameraHealth = {
    camera_id: camera.id,
    status: "active",
    last_heartbeat_at: camera.last_heartbeat_at,
    stale: false,
    metrics: { fps: 30, frames_acquired: 10, frames_inferred: 9, status: "active" },
    latest_frame_number: 7,
    latest_result: {
        model_id: "model-1",
        model_version: "1.0.0",
        image_width: 200,
        image_height: 100,
        detections: [{ class_id: 0, class_name: "Runtime scratch", confidence: 0.94, bbox: [20, 10, 120, 60] }],
        rule_evaluation: {
            decision: "FAIL",
            results: [
                {
                    rule_type: "max_defects",
                    passed: false,
                    decision_on_fail: "FAIL",
                    message: "Expected at most 0 defects.",
                    details: {},
                },
            ],
        },
        inference_latency_ms: 12.5,
    },
};

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={["/crystal/cameras/camera-1"]}>
                <Routes>
                    <Route path="/crystal/cameras/:cameraId" element={<CrystalCameraInspectionPage />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("CrystalCameraInspectionPage", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        Object.defineProperty(URL, "createObjectURL", {
            configurable: true,
            value: vi.fn(() => "blob:camera-preview"),
        });
        Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
        vi.mocked(crystalApi.getCamera).mockResolvedValue(camera);
        vi.mocked(crystalApi.getCameraHealth).mockResolvedValue(health);
        vi.mocked(crystalApi.getCameraPreview).mockResolvedValue(new Blob(["jpeg"], { type: "image/jpeg" }));
        vi.mocked(crystalApi.listInspections).mockResolvedValue([stationInspection]);
        vi.mocked(crystalApi.getInspectionResult).mockResolvedValue({
            inspection_id: stationInspection.id,
            decision: "FAIL",
            detections: [{ class_id: 0, class_name: "Station only", confidence: 0.8, bbox: [20, 10, 120, 60] }],
            rule_results: [],
        });
    });

    it("uses persisted runtime health detections and dimensions for the preview overlay", async () => {
        renderPage();

        const image = await screen.findByRole("img", { name: "Camera snapshot: Line 1" });
        expect(await screen.findByText("Runtime scratch")).toBeInTheDocument();
        expect(screen.getByText("Latest frame: 7")).toBeInTheDocument();
        expect(screen.getByText("30 fps")).toBeInTheDocument();
        expect(screen.getByText("FAIL", { exact: true })).toBeInTheDocument();
        expect(screen.queryByText("Station only")).not.toBeInTheDocument();
        expect(crystalApi.getCameraPreview).toHaveBeenCalledWith("camera-1", expect.any(AbortSignal));
        expect(crystalApi.getCameraHealth).toHaveBeenCalledWith("camera-1", expect.any(AbortSignal));
        await waitFor(() => expect(crystalApi.listInspections).not.toHaveBeenCalled());
        expect(crystalApi.getInspectionResult).not.toHaveBeenCalled();

        Object.defineProperty(image, "naturalWidth", { configurable: true, value: 200 });
        Object.defineProperty(image, "naturalHeight", { configurable: true, value: 100 });
        fireEvent.load(image);
        expect(screen.getByTestId("detection-box")).toHaveStyle({
            left: "10%",
            top: "10%",
            width: "50%",
            height: "50%",
        });
    });
});
