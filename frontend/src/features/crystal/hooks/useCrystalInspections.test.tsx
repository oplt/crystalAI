import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi, type CrystalInspectionStatus } from "@/api/crystal";
import { useAllInspectionHistory, useInspectionDetail, useInspectionHistory } from "./useCrystalInspections";

vi.mock("@/api/crystal", () => ({
    crystalApi: {
        getInspection: vi.fn(),
        getInspectionResult: vi.fn(),
        getInspectionEvidence: vi.fn(),
        listInspectionHistory: vi.fn(),
        createInspection: vi.fn(),
    },
}));

function wrapper({ children }: { children: ReactNode }) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("Crystal inspection queries", () => {
    beforeEach(() => vi.clearAllMocks());

    it("forwards project, execution, decision, and pagination filters", async () => {
        vi.mocked(crystalApi.listInspectionHistory).mockResolvedValue({ items: [], total: 0 });
        const { result } = renderHook(
            () =>
                useInspectionHistory({ projectId: "p1", status: "COMPLETED", decision: "FAIL", limit: 20, offset: 40 }),
            { wrapper },
        );

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
        expect(crystalApi.listInspectionHistory).toHaveBeenCalledWith(
            { projectId: "p1", status: "COMPLETED", decision: "FAIL", limit: 20, offset: 40 },
            expect.any(AbortSignal),
        );
    });

    it("loads every history page so overview metrics are not capped at 100", async () => {
        const items: CrystalInspectionStatus[] = Array.from({ length: 101 }, (_, index) => ({
            id: `ins-${index}`,
            project_id: "p1",
            model_version_id: "v1",
            status: "COMPLETED",
            decision: index === 100 ? "FAIL" : "PASS",
            inference_latency_ms: 10,
            created_at: "2026-01-01T00:00:00Z",
            evidence: { storage_key: `image-${index}.png`, checksum: "abc" },
        }));
        vi.mocked(crystalApi.listInspectionHistory).mockImplementation(async (options = {}) => {
            const offset = options.offset ?? 0;
            const limit = options.limit ?? 50;
            return { items: items.slice(offset, offset + limit), total: items.length };
        });
        const { result } = renderHook(() => useAllInspectionHistory("p1"), { wrapper });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
        expect(result.current.data).toHaveLength(101);
        expect(result.current.data?.[100]?.id).toBe("ins-100");
        expect(crystalApi.listInspectionHistory).toHaveBeenCalledWith(
            { projectId: "p1", limit: 100, offset: 0 },
            expect.any(AbortSignal),
        );
        expect(crystalApi.listInspectionHistory).toHaveBeenCalledWith(
            { projectId: "p1", limit: 100, offset: 100 },
            expect.any(AbortSignal),
        );
    });

    it("loads persisted results and evidence after a terminal status", async () => {
        vi.mocked(crystalApi.getInspection).mockResolvedValue({
            id: "i1",
            project_id: "p1",
            model_version_id: "v1",
            status: "COMPLETED",
            decision: "PASS",
            created_at: "2026-01-01T00:00:00Z",
            evidence: { storage_key: "image.png", checksum: "abc" },
        });
        vi.mocked(crystalApi.getInspectionResult).mockResolvedValue({
            inspection_id: "i1",
            decision: "PASS",
            detections: [],
            rule_results: [],
        });
        vi.mocked(crystalApi.getInspectionEvidence).mockResolvedValue(new Blob(["image"], { type: "image/png" }));
        const { result } = renderHook(() => useInspectionDetail("p1", "i1"), { wrapper });

        await waitFor(() => expect(result.current.resultQuery.isSuccess).toBe(true));
        await waitFor(() => expect(result.current.evidenceQuery.isSuccess).toBe(true));
        expect(crystalApi.getInspectionResult).toHaveBeenCalledWith("i1", expect.any(AbortSignal));
        expect(crystalApi.getInspectionEvidence).toHaveBeenCalledWith("i1", expect.any(AbortSignal));
    });
});
