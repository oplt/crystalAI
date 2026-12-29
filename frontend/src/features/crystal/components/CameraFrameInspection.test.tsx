import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CrystalCamera } from "@/api/crystal";
import { CameraFrameInspection } from "./CameraFrameInspection";

const mocks = vi.hoisted(() => ({
    mutate: vi.fn(),
    stream: {
        frame: undefined as Blob | undefined,
        error: null as unknown,
        isLoading: false,
        retry: vi.fn(),
    },
}));

vi.mock("../hooks/useCrystalCameraStream", () => ({ useCrystalCameraStream: () => mocks.stream }));
vi.mock("../hooks/useCrystalModels", () => ({
    useCrystalModels: () => ({
        approvedVersions: [
            {
                model: { id: "model-1", name: "Defect detector" },
                version: { id: "version-1", version: "1.0.0", format: "ONNX" },
            },
        ],
        isLoading: false,
        error: null,
    }),
}));
vi.mock("../hooks/useCrystalInspections", () => ({
    useCrystalInspectionWorkspace: () => ({
        createMutation: { isPending: false, error: null, mutate: mocks.mutate },
    }),
}));

const camera: CrystalCamera = {
    id: "camera-1",
    station_id: "station",
    name: "Test",
    source_type: "usb",
    source_config_json: { device: 0 },
    status: "online",
    last_heartbeat_at: null,
    preview_updated_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

function renderPanel() {
    return render(
        <MemoryRouter>
            <CameraFrameInspection camera={camera} />
        </MemoryRouter>,
    );
}

function selectModel() {
    fireEvent.change(screen.getByLabelText("Approved model version"), { target: { value: "version-1" } });
}

beforeEach(() => {
    mocks.mutate.mockClear();
    mocks.stream.frame = undefined;
    mocks.stream.error = null;
});

describe("CameraFrameInspection", () => {
    it("waits for a camera frame before allowing submission", () => {
        renderPanel();

        expect(screen.getByText("Waiting for a camera frame…")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Inspect frame" })).toBeDisabled();
        expect(mocks.mutate).not.toHaveBeenCalled();
    });

    it("requires an approved model version even when a frame is ready", () => {
        mocks.stream.frame = new Blob(["frame"], { type: "image/jpeg" });
        renderPanel();

        expect(screen.getByRole("button", { name: "Inspect frame" })).toBeDisabled();
        selectModel();
        expect(screen.getByRole("button", { name: "Inspect frame" })).toBeEnabled();
    });

    it("submits the captured frame as the inspection image", () => {
        mocks.stream.frame = new Blob(["frame"], { type: "image/jpeg" });
        renderPanel();
        selectModel();

        fireEvent.click(screen.getByRole("button", { name: "Inspect frame" }));

        expect(mocks.mutate).toHaveBeenCalledTimes(1);
        const input = mocks.mutate.mock.calls[0][0];
        expect(input.modelVersionId).toBe("version-1");
        expect(input.rules).toEqual([]);
        expect(input.file).toBeInstanceOf(File);
        expect(input.file.name).toBe("camera-camera-1-frame.jpg");
        expect(input.file.type).toBe("image/jpeg");
        expect(input.idempotencyKey).toBeTruthy();
    });

    it("shows a stream error instead of a frame", () => {
        mocks.stream.error = new Error("Stream unavailable");
        renderPanel();

        expect(screen.getByText("Camera frame unavailable")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Inspect frame" })).toBeDisabled();
    });
});
