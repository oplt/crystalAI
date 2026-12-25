import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import type { CameraResponse } from "@/lib/generated/types";
import CrystalCamerasPage from "./CrystalCamerasPage";

vi.mock("@/api/crystal", () => ({
    crystalApi: {
        overview: vi.fn(),
        listStations: vi.fn(),
        listCameras: vi.fn(),
        createCamera: vi.fn(),
        updateCamera: vi.fn(),
        deleteCamera: vi.fn(),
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

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={["/crystal/cameras"]}>
                <CrystalCamerasPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("CrystalCamerasPage", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(crystalApi.overview).mockResolvedValue({
            accessible_project_count: 1,
            project: null,
            projects: [{ id: "project-1", name: "Plant" }],
            modules: [],
        });
        vi.mocked(crystalApi.listStations).mockResolvedValue([
            {
                id: "station-1",
                project_id: "project-1",
                name: "Station 1",
                description: null,
                location: null,
                status: "active",
                config_json: {},
            },
        ]);
        vi.mocked(crystalApi.listCameras).mockResolvedValue([camera]);
        vi.mocked(crystalApi.createCamera).mockResolvedValue(camera);
        vi.mocked(crystalApi.updateCamera).mockResolvedValue(camera);
        vi.mocked(crystalApi.deleteCamera).mockResolvedValue(undefined);
    });

    it("creates a camera with project, station, and RTSP source configuration", async () => {
        const user = userEvent.setup();
        renderPage();

        await waitFor(() => expect(screen.getByLabelText("Project")).toHaveValue("project-1"));
        await user.type(await screen.findByLabelText("Camera name"), "Line 2");
        await user.selectOptions(screen.getByLabelText("Station"), "station-1");
        await user.selectOptions(screen.getByLabelText("Source type"), "rtsp");
        await user.type(screen.getByLabelText("RTSP URL"), "rtsp://camera.local/live");
        await user.click(screen.getByRole("button", { name: "Create camera" }));

        await waitFor(() =>
            expect(crystalApi.createCamera).toHaveBeenCalledWith({
                project_id: "project-1",
                station_id: "station-1",
                name: "Line 2",
                source_type: "rtsp",
                source_config: { url: "rtsp://camera.local/live" },
            }),
        );
    });

    it("edits and deletes an existing camera", async () => {
        const user = userEvent.setup();
        renderPage();

        expect(await screen.findByText("Line 1")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Edit Line 1" }));
        const nameInput = screen.getByLabelText("Camera name");
        await user.clear(nameInput);
        await user.type(nameInput, "Line 1 updated");
        await user.click(screen.getByRole("button", { name: "Save changes" }));
        await waitFor(() =>
            expect(crystalApi.updateCamera).toHaveBeenCalledWith("camera-1", {
                station_id: "station-1",
                name: "Line 1 updated",
                source_type: "mp4",
                source_config: { path: "line-1.mp4" },
            }),
        );

        await user.click(screen.getByRole("button", { name: "Delete Line 1" }));
        await user.click(await screen.findByRole("button", { name: "Delete camera" }));
        await waitFor(() => expect(crystalApi.deleteCamera).toHaveBeenCalledWith("camera-1"));
    });
});
