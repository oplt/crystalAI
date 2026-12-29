import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { crystalApi, type CrystalCamera } from "@/api/crystal";
import { CameraPreview } from "./CameraPreview";

afterEach(() => vi.restoreAllMocks());

it("shows a failed manual preview refresh before the first published snapshot", async () => {
    vi.spyOn(crystalApi, "getCameraPreview").mockRejectedValue(new Error("Preview unavailable"));
    vi.spyOn(crystalApi, "streamCameraPreview").mockRejectedValue(new Error("Preview unavailable"));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const camera: CrystalCamera = {
        id: "camera",
        station_id: "station",
        name: "Test",
        source_type: "usb",
        source_config_json: { device: 0 },
        status: "offline",
        last_heartbeat_at: null,
        preview_updated_at: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
    };
    const view = render(
        <QueryClientProvider client={client}>
            <CameraPreview camera={camera} />
        </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Stop preview" }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh preview" }));
    await waitFor(() => expect(screen.getByText("Camera preview unavailable")).toBeInTheDocument());

    view.unmount();
    client.clear();
});
