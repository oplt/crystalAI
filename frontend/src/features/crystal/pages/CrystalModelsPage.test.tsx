import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import CrystalModelsPage from "./CrystalModelsPage";

vi.mock("@/api/crystal", () => ({
    crystalApi: {
        overview: vi.fn(),
        listModels: vi.fn(),
        getModel: vi.fn(),
        createModel: vi.fn(),
        uploadModelVersion: vi.fn(),
        validateModelVersion: vi.fn(),
        approveModelVersion: vi.fn(),
        archiveModelVersion: vi.fn(),
    },
}));

const model = {
    id: "m1",
    project_id: "p1",
    name: "surface-detector",
    task_type: "object_detection",
    description: null,
    created_by_id: "u1",
    created_at: "2026-12-25T00:00:00Z",
    updated_at: "2026-12-25T00:00:00Z",
};

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter>
                <CrystalModelsPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("CrystalModelsPage", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(crystalApi.overview).mockResolvedValue({
            accessible_project_count: 1,
            project: null,
            projects: [{ id: "p1", name: "Plant" }],
            modules: [],
        });
        vi.mocked(crystalApi.listModels).mockResolvedValue([model]);
        vi.mocked(crystalApi.getModel).mockResolvedValue({
            ...model,
            versions: [
                {
                    id: "v1",
                    model_id: "m1",
                    version: "1.0.0",
                    format: "onnx",
                    storage_key: "crystal/models/p1/m1/1.0.0/m.onnx",
                    checksum: "abc123",
                    metadata_json: { input_width: 640, input_height: 640 },
                    status: "ready",
                    validation_error: null,
                    created_by_id: "u1",
                    approved_by_id: null,
                    approved_at: null,
                    created_at: "2026-12-25T00:00:00Z",
                    updated_at: "2026-12-25T00:00:00Z",
                },
            ],
        });
    });

    it("renders registered models and version lifecycle status", async () => {
        renderPage();

        expect((await screen.findAllByText("surface-detector")).length).toBeGreaterThan(0);
        expect(screen.getByText("v1.0.0")).toBeInTheDocument();
        expect(screen.getByText("ready")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Approve 1.0.0" })).toBeInTheDocument();
    });
});
