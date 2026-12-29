import { afterEach, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { ApiError } from "@/lib/api";
import { CameraStreamPool } from "./cameraStreamPool";
import { PreviewFrameError } from "./previewFrames";

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});

it("shares one preview request and aborts it after the last consumer releases", async () => {
    const cancel = vi.fn();
    const open = vi
        .spyOn(crystalApi, "streamCameraPreview")
        .mockResolvedValue(new Response(new ReadableStream<Uint8Array>({ cancel })));
    const pool = new CameraStreamPool();
    const entry = pool.connection("camera");
    const releaseOne = entry.acquire("rtsp");
    const releaseTwo = entry.acquire("rtsp");

    await vi.waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    const signal = open.mock.calls[0][1];
    releaseOne();
    expect(signal?.aborted).toBe(false);
    releaseTwo();
    await vi.waitFor(() => expect(signal?.aborted).toBe(true));
    await vi.waitFor(() => expect(cancel).toHaveBeenCalled());
    pool.dispose();
});

it("aborts and clears a previous source before connecting the changed source", async () => {
    const signals: AbortSignal[] = [];
    vi.spyOn(crystalApi, "streamCameraPreview").mockImplementation((_id, signal) => {
        if (signal) signals.push(signal);
        return Promise.resolve(new Response(new ReadableStream<Uint8Array>()));
    });
    const pool = new CameraStreamPool();
    const entry = pool.connection("camera");
    const releaseOld = entry.acquire("rtsp://one");
    await vi.waitFor(() => expect(signals).toHaveLength(1));
    const releaseNew = entry.acquire("rtsp://two");
    await vi.waitFor(() => expect(signals).toHaveLength(2));

    expect(signals[0].aborted).toBe(true);
    expect(signals[1].aborted).toBe(false);
    expect(entry.getSnapshot().frame).toBeUndefined();
    releaseOld();
    releaseNew();
    pool.dispose();
});

it("retries transient failures with bounded backoff and recovers on a frame", async () => {
    vi.useFakeTimers();
    const open = vi
        .spyOn(crystalApi, "streamCameraPreview")
        .mockRejectedValueOnce(new ApiError({ status: 503, detail: "busy", fieldErrors: {} }))
        .mockResolvedValueOnce(
            new Response(
                new ReadableStream<Uint8Array>({
                    start(controller) {
                        controller.enqueue(new Uint8Array([0, 0, 0, 6, 255, 216, 255, 1, 255, 217]));
                    },
                }),
            ),
        );
    const pool = new CameraStreamPool();
    const entry = pool.connection("camera");
    const release = entry.acquire("rtsp");
    await Promise.resolve();
    await Promise.resolve();
    expect(open).toHaveBeenCalledTimes(1);
    expect(entry.getSnapshot().error).toBeInstanceOf(ApiError);

    await vi.advanceTimersByTimeAsync(1_999);
    expect(open).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    await vi.waitFor(() => expect(entry.getSnapshot().frame?.size).toBe(6));
    expect(open).toHaveBeenCalledTimes(2);
    release();
    pool.dispose();
});

it("does not retry authentication failures", async () => {
    vi.useFakeTimers();
    const open = vi
        .spyOn(crystalApi, "streamCameraPreview")
        .mockRejectedValue(new ApiError({ status: 401, detail: "unauthorized", fieldErrors: {} }));
    const pool = new CameraStreamPool();
    const release = pool.connection("camera").acquire("rtsp");
    await Promise.resolve();
    await Promise.resolve();
    expect(open).toHaveBeenCalledTimes(1);
    expect(pool.connection("camera").getSnapshot().error).toBeInstanceOf(ApiError);
    await vi.advanceTimersByTimeAsync(60_000);

    expect(open).toHaveBeenCalledTimes(1);
    release();
    pool.dispose();
});

it("does not retry malformed preview framing", async () => {
    vi.useFakeTimers();
    const open = vi.spyOn(crystalApi, "streamCameraPreview").mockResolvedValue(
        new Response(
            new ReadableStream<Uint8Array>({
                start(controller) {
                    controller.enqueue(new Uint8Array([0, 0, 0, 6, 0, 1, 2, 3, 4, 5]));
                },
            }),
        ),
    );
    const pool = new CameraStreamPool();
    const entry = pool.connection("camera");
    const release = entry.acquire("rtsp");
    for (let turn = 0; turn < 8; turn += 1) await Promise.resolve();
    expect(entry.getSnapshot().error).toBeInstanceOf(PreviewFrameError);
    await vi.advanceTimersByTimeAsync(60_000);

    expect(open).toHaveBeenCalledTimes(1);
    release();
    pool.dispose();
});

it("suspends active streams and reconnects when resumed", async () => {
    const signals: AbortSignal[] = [];
    vi.spyOn(crystalApi, "streamCameraPreview").mockImplementation((_id, signal) => {
        if (signal) signals.push(signal);
        return Promise.resolve(new Response(new ReadableStream<Uint8Array>()));
    });
    const pool = new CameraStreamPool();
    const release = pool.connection("camera").acquire("rtsp");
    await vi.waitFor(() => expect(signals).toHaveLength(1));
    pool.setSuspended(true);
    expect(signals[0].aborted).toBe(true);
    pool.setSuspended(false);
    await vi.waitFor(() => expect(signals).toHaveLength(2));
    release();
    pool.dispose();
});
