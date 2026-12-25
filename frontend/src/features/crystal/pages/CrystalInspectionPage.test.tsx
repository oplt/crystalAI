import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi, type CrystalInspectionStatus } from "@/api/crystal";
import CrystalInspectionPage from "./CrystalInspectionPage";

vi.mock("@/api/crystal", () => ({
    crystalApi: {
        overview: vi.fn(),
        listModels: vi.fn(),
        getModel: vi.fn(),
        createInspection: vi.fn(),
        getInspection: vi.fn(),
        getInspectionResult: vi.fn(),
        getInspectionEvidence: vi.fn(),
        listInspectionHistory: vi.fn(),
        listInspections: vi.fn(),
    },
}));

const model = {
    id: "m1",
    project_id: "p1",
    name: "surface-detector",
    task_type: "object_detection",
    description: null,
    created_by_id: "u1",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

function inspection(status: Partial<CrystalInspectionStatus> = {}): CrystalInspectionStatus {
    return {
        id: "i1",
        project_id: "p1",
        model_version_id: "v1",
        model_version: "1.0.0",
        status: "QUEUED",
        decision: null,
        created_at: "2026-01-01T00:00:00Z",
        evidence: {
            storage_key: "evidence.png",
            original_filename: "evidence.png",
            content_type: "image/png",
            checksum: "abc",
        },
        ...status,
    };
}

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={["/crystal/inspections/new"]}>
                <CrystalInspectionPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("CrystalInspectionPage", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:inspection") });
        Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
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
                    storage_key: "model.onnx",
                    checksum: "abc",
                    metadata_json: {},
                    status: "approved",
                    validation_error: null,
                    created_by_id: "u1",
                    approved_by_id: "u1",
                    approved_at: "2026-01-01T00:00:00Z",
                    created_at: "2026-01-01T00:00:00Z",
                    updated_at: "2026-01-01T00:00:00Z",
                },
            ],
        });
        vi.mocked(crystalApi.createInspection).mockResolvedValue(inspection());
        vi.mocked(crystalApi.getInspection).mockResolvedValue(
            inspection({ status: "COMPLETED", decision: "FAIL", inference_latency_ms: 42.5 }),
        );
        vi.mocked(crystalApi.getInspectionResult).mockResolvedValue({
            inspection_id: "i1",
            decision: "FAIL",
            detections: [{ class_id: 0, class_name: "Scratch", confidence: 0.94, bbox: [1, 2, 30, 40] }],
            rule_results: [{ rule_type: "max_defects", passed: false, message: "Expected at most 0 defects." }],
            inference_latency_ms: 42.5,
        });
        vi.mocked(crystalApi.getInspectionEvidence).mockResolvedValue(new Blob(["image"], { type: "image/png" }));
    });

    it("submits an image with an approved version and renders the persisted result", async () => {
        const user = userEvent.setup();
        renderPage();

        await waitFor(() => expect(screen.getByLabelText("Project")).toHaveValue("p1"));
        await waitFor(() => expect(screen.getByLabelText("Approved model version")).toBeEnabled());
        await user.selectOptions(screen.getByLabelText("Approved model version"), "v1");
        const image = new File(["png"], "evidence.png", { type: "image/png" });
        await user.upload(screen.getByLabelText("Inspection image file"), image);
        await user.click(screen.getByRole("button", { name: "Start inspection" }));

        await waitFor(() => expect(crystalApi.createInspection).toHaveBeenCalledOnce());
        expect(await screen.findByText("FAIL")).toBeInTheDocument();
        expect((await screen.findAllByText("Scratch")).length).toBeGreaterThan(0);
        expect(screen.getByText("42.5 ms")).toBeInTheDocument();
        expect(crystalApi.getInspectionResult).toHaveBeenCalledWith("i1", expect.any(AbortSignal));
    });
});
