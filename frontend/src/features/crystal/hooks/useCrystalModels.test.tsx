import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { crystalApi, type CrystalModelDetail } from "@/api/crystal";
import { useCrystalModels } from "./useCrystalModels";

afterEach(() => vi.restoreAllMocks());

it("loads model versions with the model list instead of requesting each model separately", async () => {
    const model: CrystalModelDetail = {
        id: "model-1",
        name: "Classifier",
        task_type: "classification",
        description: null,
        license_json: {},
        created_by_id: "user-1",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
        versions: [],
    };
    const listModels = vi.spyOn(crystalApi, "listModels").mockResolvedValue([model]);
    const getModel = vi.spyOn(crystalApi, "getModel");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );

    const { result, unmount } = renderHook(() => useCrystalModels(), { wrapper });

    await waitFor(() => expect(result.current.details).toEqual([model]));
    expect(listModels).toHaveBeenCalledTimes(1);
    expect(getModel).not.toHaveBeenCalled();

    unmount();
    client.clear();
});
