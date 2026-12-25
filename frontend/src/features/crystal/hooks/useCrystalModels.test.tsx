import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { useCrystalModels } from "./useCrystalModels";

vi.mock("@/api/crystal", () => ({ crystalApi: { listModels: vi.fn(), getModel: vi.fn() } }));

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

function version(id: string, status: string) {
    return {
        id,
        model_id: "m1",
        version: id,
        format: "onnx",
        storage_key: `${id}.onnx`,
        checksum: "abc",
        metadata_json: {},
        status,
        validation_error: null,
        created_by_id: "u1",
        approved_by_id: null,
        approved_at: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
    };
}

function wrapper({ children }: { children: ReactNode }) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("useCrystalModels", () => {
    beforeEach(() => vi.clearAllMocks());

    it("exposes only approved versions to the inspection selector", async () => {
        vi.mocked(crystalApi.listModels).mockResolvedValue([model]);
        vi.mocked(crystalApi.getModel).mockResolvedValue({
            ...model,
            versions: [version("ready-version", "ready"), version("approved-version", "approved")],
        });
        const { result } = renderHook(() => useCrystalModels("p1"), { wrapper });

        await waitFor(() => expect(result.current.approvedVersions).toHaveLength(1));
        expect(result.current.approvedVersions[0].version.id).toBe("approved-version");
        expect(crystalApi.listModels).toHaveBeenCalledWith("p1", expect.any(AbortSignal));
    });
});
