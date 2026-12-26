import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { useCrystalCameraPreview } from "./useCrystalCameras";

afterEach(() => vi.restoreAllMocks());

it("fetches preview bytes only when the camera reports a new snapshot", async () => {
    const fetchPreview = vi.spyOn(crystalApi, "getCameraPreview").mockResolvedValue(new Blob(["snapshot"]));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { rerender, unmount } = renderHook(
        ({ updatedAt }: { updatedAt: string | null }) => useCrystalCameraPreview("camera", updatedAt),
        { wrapper, initialProps: { updatedAt: null as string | null } },
    );
    expect(fetchPreview).not.toHaveBeenCalled();
    rerender({ updatedAt: "2026-01-01T00:00:00Z" });
    await waitFor(() => expect(fetchPreview).toHaveBeenCalledTimes(1));
    rerender({ updatedAt: "2026-01-01T00:00:00Z" });
    expect(fetchPreview).toHaveBeenCalledTimes(1);
    rerender({ updatedAt: "2026-01-01T00:00:05Z" });
    await waitFor(() => expect(fetchPreview).toHaveBeenCalledTimes(2));
    unmount();
    client.clear();
});
