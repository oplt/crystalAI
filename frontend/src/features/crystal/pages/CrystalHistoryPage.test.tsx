import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi, type CrystalInspectionStatus } from "@/api/crystal";
import { ApiError } from "@/lib/api";
import CrystalHistoryPage from "./CrystalHistoryPage";

vi.mock("@/api/crystal", () => ({
    crystalApi: {
        overview: vi.fn(),
        listInspectionHistory: vi.fn(),
    },
}));

const item: CrystalInspectionStatus = {
    id: "ins-1",
    project_id: "p1",
    model_version_id: "v1",
    model_version: "1.0.0",
    status: "COMPLETED",
    decision: "FAIL",
    inference_latency_ms: 42.5,
    created_at: "2026-01-01T00:00:00Z",
    evidence: { storage_key: "evidence.png", checksum: "abc" },
};

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={["/crystal/history"]}>
                <CrystalHistoryPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("CrystalHistoryPage", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(crystalApi.overview).mockResolvedValue({
            accessible_project_count: 1,
            project: null,
            projects: [{ id: "p1", name: "Plant" }],
            modules: [],
        });
        vi.mocked(crystalApi.listInspectionHistory).mockResolvedValue({ items: [item], total: 31 });
    });

    it("applies filters and requests the next history page", async () => {
        const user = userEvent.setup();
        renderPage();
        expect(await screen.findByText("ins-1")).toBeInTheDocument();

        await user.selectOptions(screen.getByLabelText("Decision"), "FAIL");
        await user.selectOptions(screen.getByLabelText("Execution"), "COMPLETED");
        await user.click(screen.getByRole("button", { name: "Next" }));

        await waitFor(() => {
            expect(crystalApi.listInspectionHistory).toHaveBeenLastCalledWith(
                expect.objectContaining({
                    projectId: "p1",
                    decision: "FAIL",
                    status: "COMPLETED",
                    limit: 20,
                    offset: 20,
                }),
                expect.any(AbortSignal),
            );
        });
    });

    it("shows a permission-denied state for forbidden history", async () => {
        vi.mocked(crystalApi.listInspectionHistory).mockRejectedValue(
            new ApiError({ status: 403, detail: "Forbidden", fieldErrors: {} }),
        );
        renderPage();
        expect(await screen.findByText("Permission denied")).toBeInTheDocument();
    });
});
