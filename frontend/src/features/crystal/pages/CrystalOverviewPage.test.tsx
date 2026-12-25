import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi, type CrystalInspectionStatus } from "@/api/crystal";
import CrystalOverviewPage from "./CrystalOverviewPage";

vi.mock("@/api/crystal", () => ({
    crystalApi: { overview: vi.fn(), listInspectionHistory: vi.fn() },
}));

const item: CrystalInspectionStatus = {
    id: "ins-real",
    project_id: "p1",
    model_version_id: "v1",
    status: "COMPLETED",
    decision: "PASS",
    inference_latency_ms: 12,
    created_at: "2026-01-01T00:00:00Z",
    evidence: { storage_key: "real.png", checksum: "abc" },
};

describe("CrystalOverviewPage", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(crystalApi.overview).mockResolvedValue({
            accessible_project_count: 1,
            project: null,
            projects: [{ id: "p1", name: "Plant" }],
            modules: [{ key: "inspections", available: true }],
        });
        vi.mocked(crystalApi.listInspectionHistory).mockResolvedValue({
            items: [item, { ...item, id: "ins-2" }],
            total: 2,
        });
    });

    it("shows recent real inspections and derives overview metrics", async () => {
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={client}>
                <MemoryRouter>
                    <CrystalOverviewPage />
                </MemoryRouter>
            </QueryClientProvider>,
        );

        expect(await screen.findByText("ins-real")).toBeInTheDocument();
        expect(screen.getByText("Passed")).toBeInTheDocument();
        expect(screen.getAllByText("Inspections").length).toBeGreaterThan(0);
        expect(crystalApi.listInspectionHistory).toHaveBeenCalledWith(
            { projectId: "p1", limit: 100, offset: 0 },
            expect.any(AbortSignal),
        );
    });
});
