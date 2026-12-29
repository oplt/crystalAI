import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { crystalApi, type CrystalCamera } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { CameraConnectionsProvider } from "./CameraConnectionsProvider";
import { useCrystalCameraStream } from "./hooks/useCrystalCameraStream";

const camera: CrystalCamera = {
    id: "saved",
    name: "Test",
    station_id: "station",
    source_type: "rtsp",
    source_config_json: { url: "rtsp://192.168.0.216:8554/" },
    status: "offline",
    last_heartbeat_at: null,
    preview_updated_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};
const sourceKey = `${camera.source_type}:${JSON.stringify(camera.source_config_json)}`;

afterEach(() => vi.restoreAllMocks());

function DetailViewer() {
    useCrystalCameraStream(camera.id, true, sourceKey);
    return <p>Live inspection</p>;
}

function setup() {
    const cancel = vi.fn();
    vi.spyOn(crystalApi, "listCameras").mockResolvedValue([camera, { ...camera, id: "parked", status: "inactive" }]);
    const open = vi
        .spyOn(crystalApi, "streamCameraPreview")
        .mockImplementation(async () => new Response(new ReadableStream<Uint8Array>({ cancel })));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const content = (enabled = true, detail = false) => (
        <QueryClientProvider client={client}>
            <CameraConnectionsProvider enabled={enabled}>
                {detail ? <DetailViewer /> : <p>App home</p>}
            </CameraConnectionsProvider>
        </QueryClientProvider>
    );
    return { client, open, cancel, content };
}

it("connects enabled saved cameras on app open and reuses the connection on live-page entry", async () => {
    const { client, open, cancel, content } = setup();
    const view = render(content());
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    expect(open.mock.calls[0][0]).toBe("saved");
    view.rerender(content(true, true));
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    view.rerender(content());
    expect(cancel).not.toHaveBeenCalled();
    view.unmount();
    await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
    client.clear();
});

it("rechecks changed saved settings and releases cameras that become inactive", async () => {
    const { client, open, cancel, content } = setup();
    const view = render(content());
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    act(() =>
        client.setQueryData(queryKeys.crystal.camerasAll, [
            { ...camera, source_config_json: { url: "rtsp://192.168.0.216:8554/updated" } },
        ]),
    );
    await waitFor(() => expect(open).toHaveBeenCalledTimes(2));
    act(() => client.setQueryData(queryKeys.crystal.camerasAll, [{ ...camera, status: "inactive" }]));
    await waitFor(() => expect(cancel).toHaveBeenCalledTimes(2));
    view.unmount();
    client.clear();
});

it("does not fetch or connect cameras before authentication and stops them on sign-out", async () => {
    const { client, open, cancel, content } = setup();
    const view = render(content(false));
    expect(crystalApi.listCameras).not.toHaveBeenCalled();
    expect(open).not.toHaveBeenCalled();
    view.rerender(content());
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    view.rerender(content(false));
    await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
    view.unmount();
    client.clear();
});
