import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CameraResponse } from "@/lib/generated/types";
import { CameraCard } from "./CameraCard";

const camera: CameraResponse = {
    id: "camera-1",
    project_id: "project-1",
    station_id: "station-1",
    name: "Line 1",
    source_type: "rtsp",
    source_config_json: { url: "rtsp://user:secret@camera.local:554/live?token=secret" },
    status: "active",
    last_heartbeat_at: null,
    preview_updated_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

describe("CameraCard", () => {
    it("does not expose RTSP credentials or query tokens", () => {
        render(
            <MemoryRouter>
                <CameraCard camera={camera} onEdit={vi.fn()} onDelete={vi.fn()} />
            </MemoryRouter>,
        );

        expect(screen.getByText("RTSP camera.local:554/live")).toBeInTheDocument();
        expect(screen.queryByText(/secret/)).not.toBeInTheDocument();
    });
});
