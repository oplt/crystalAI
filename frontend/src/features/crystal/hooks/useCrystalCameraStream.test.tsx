import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { useCrystalCameraStream } from "./useCrystalCameraStream";

afterEach(() => vi.restoreAllMocks());

it("receives live frames without a recipe and cancels capture on unmount", async () => {
    const cancel = vi.fn();
    const body = new ReadableStream<Uint8Array>({
        start(controller) {
            controller.enqueue(new Uint8Array([0, 0, 0, 6, 255, 216, 255, 1, 255, 217]));
        },
        cancel,
    });
    const open = vi.spyOn(crystalApi, "streamCameraPreview").mockResolvedValue(new Response(body));
    const hook = renderHook(() => useCrystalCameraStream("camera", true, "rtsp"));
    await waitFor(() => expect(hook.result.current.frame?.size).toBe(6));
    const signal = open.mock.calls[0][1];
    hook.unmount();
    expect(signal?.aborted).toBe(true);
    await waitFor(() => expect(cancel).toHaveBeenCalled());
});

it("does not start inactive capture and surfaces setup failures with explicit retry", async () => {
    const open = vi.spyOn(crystalApi, "streamCameraPreview").mockRejectedValue(new Error("Camera offline"));
    const hook = renderHook(({ enabled }) => useCrystalCameraStream("camera", enabled, "rtsp"), {
        initialProps: { enabled: false },
    });
    expect(open).not.toHaveBeenCalled();
    hook.rerender({ enabled: true });
    await waitFor(() => expect(hook.result.current.error).toBeInstanceOf(Error));
    act(() => hook.result.current.retry());
    await waitFor(() => expect(open).toHaveBeenCalledTimes(2));
    hook.unmount();
});
