import { expect, test, type Page, type Route } from "@playwright/test";

const jpeg = Buffer.from(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAAKABQDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAAAP/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/AL+AAAD/2Q==",
    "base64",
);

const user = {
    id: "user-1",
    email: "camera@example.test",
    full_name: "Camera Tester",
    is_verified: true,
    is_admin: false,
    mfa_enabled: false,
};

const station = {
    id: "station-1",
    name: "Station 1",
    description: null,
    location: null,
    status: "active",
    config_json: {},
};

const camera = {
    id: "camera-1",
    station_id: "station-1",
    name: "Line 1",
    source_type: "mp4",
    source_config_json: { path: "line-1.mp4" },
    status: "active",
    last_heartbeat_at: "2026-01-01T00:00:00Z",
    preview_updated_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

async function json(route: Route, body: unknown, status = 200) {
    await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

async function mockCameraApi(page: Page, previewMatchesResult = true) {
    let cameras = [camera];
    let previewRequests = 0;
    await page.route("**/api/v1/**", async (route) => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        if (path.endsWith("/auth/me")) return json(route, user);
        if (path.endsWith("/crystal/overview")) {
            return json(route, {
                modules: [],
            });
        }
        if (path.endsWith("/crystal/stations")) return json(route, [station]);
        if (path.endsWith("/crystal/cameras")) {
            if (request.method() === "POST") {
                const payload = request.postDataJSON();
                const created = {
                    ...camera,
                    ...payload,
                    id: "camera-2",
                    source_config_json: payload.source_config,
                };
                cameras = [...cameras, created];
                return json(route, created, 201);
            }
            return json(route, cameras);
        }
        if (path.endsWith("/crystal/cameras/camera-1/health")) {
            return json(route, {
                camera_id: "camera-1",
                status: "active",
                last_heartbeat_at: camera.last_heartbeat_at,
                stale: false,
                preview_matches_result: previewMatchesResult,
                metrics: { fps: 30, frames_acquired: 10, frames_inferred: 9, status: "active" },
                latest_frame_number: 7,
                latest_result: {
                    model_id: "model-1",
                    model_version: "1.0.0",
                    image_width: 20,
                    image_height: 10,
                    detections: [{ class_id: 0, class_name: "Scratch", confidence: 0.94, bbox: [2, 1, 12, 6] }],
                    rule_evaluation: {
                        decision: "FAIL",
                        results: [
                            {
                                rule_type: "max_defects",
                                passed: false,
                                decision_on_fail: "FAIL",
                                message: "Expected at most 0 defects.",
                                details: {},
                            },
                        ],
                    },
                    inference_latency_ms: 12.5,
                },
            });
        }
        if (path.endsWith("/crystal/cameras/camera-1/preview")) {
            previewRequests += 1;
            return route.fulfill({ status: 200, contentType: "image/jpeg", body: jpeg });
        }
        const detailMatch = path.match(/\/crystal\/cameras\/([^/]+)$/);
        if (detailMatch) {
            const id = decodeURIComponent(detailMatch[1]);
            const existing = cameras.find((item) => item.id === id);
            if (!existing) return json(route, { detail: "Not found" }, 404);
            if (request.method() === "PATCH") {
                const payload = request.postDataJSON();
                Object.assign(existing, payload, {
                    source_config_json: payload.source_config ?? existing.source_config_json,
                });
                return json(route, existing);
            }
            if (request.method() === "DELETE") {
                cameras = cameras.filter((item) => item.id !== id);
                return route.fulfill({ status: 204 });
            }
            return json(route, existing);
        }
        return json(route, { detail: "Not found" }, 404);
    });
    return { previewRequests: () => previewRequests };
}

test("camera management creates, edits, and deletes a source configuration", async ({ page }) => {
    await mockCameraApi(page);
    await page.goto("/crystal/cameras");

    await expect(page.getByRole("heading", { name: "Cameras", exact: true })).toBeVisible();
    await expect(page.getByText("Line 1", { exact: true })).toBeVisible();
    await page.getByLabel("Camera name").fill("Line 2");
    await page.getByLabel("Station", { exact: true }).selectOption("station-1");
    await page.getByLabel("Source type").selectOption("rtsp");
    await page.getByLabel("RTSP URL").fill("rtsp://camera.local/live");
    await page.getByRole("button", { name: "Create camera", exact: true }).click();
    await expect(page.getByText("Line 2", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Edit Line 2", exact: true }).click();
    await page.getByLabel("Camera name").fill("Line 2 updated");
    await page.getByRole("button", { name: "Save changes", exact: true }).click();
    await expect(page.getByText("Line 2 updated", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Delete Line 2 updated", exact: true }).click();
    await page.getByRole("button", { name: "Delete camera", exact: true }).click();
    await expect(page.getByText("Line 2 updated", { exact: true })).not.toBeVisible();
});

test("live inspection loads an authenticated JPEG and renders persisted runtime detections", async ({ page }) => {
    const mocks = await mockCameraApi(page);
    await page.goto("/crystal/cameras/camera-1");

    await page.getByRole("button", { name: "Stop preview", exact: true }).click();
    await expect(page.getByRole("img", { name: "Camera snapshot: Line 1", exact: true })).toBeVisible();
    await expect(page.getByText("30 fps", { exact: true })).toBeVisible();
    await expect(page.getByText("Latest frame: 7", { exact: true })).toBeVisible();
    await expect(page.getByText("FAIL", { exact: true })).toBeVisible();
    await expect(page.getByText("Detection visualization with 1 detection", { exact: true })).toBeAttached();
    await expect(page.getByTestId("detection-box").first()).toBeVisible();
    await expect(page.getByText("Scratch", { exact: true }).first()).toBeVisible();
    expect(mocks.previewRequests()).toBeGreaterThan(0);
});

test("live camera preview starts without a recipe or a published snapshot", async ({ page }) => {
    await mockCameraApi(page);
    await page.route("**/api/v1/crystal/cameras/camera-1", (route) =>
        json(route, {
            ...camera,
            source_type: "rtsp",
            source_config_json: { url: "rtsp://192.168.0.216:8554/" },
            preview_updated_at: null,
            last_heartbeat_at: null,
            status: "offline",
        }),
    );
    await page.route("**/api/v1/crystal/cameras/camera-1/health", (route) =>
        json(route, {
            camera_id: camera.id,
            status: "offline",
            stale: true,
            last_heartbeat_at: null,
            metrics: {},
            latest_frame_number: null,
            latest_result: null,
        }),
    );
    const header = Buffer.alloc(4);
    header.writeUInt32BE(jpeg.length);
    await page.route("**/api/v1/crystal/cameras/camera-1/preview/stream", (route) =>
        route.fulfill({
            status: 200,
            contentType: "application/octet-stream",
            body: Buffer.concat([header, jpeg]),
        }),
    );
    await page.goto("/crystal/cameras/camera-1");
    const image = page.getByRole("img", { name: "Camera snapshot: Line 1", exact: true });
    await expect(image).toBeVisible();
    await expect(image).toHaveJSProperty("naturalWidth", 20);
    await expect(page.getByTestId("detection-box")).toHaveCount(0);
    await expect(page.getByText("No runtime result yet", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Stop preview", exact: true }).click();
    await expect(page.getByRole("button", { name: "Start live preview", exact: true })).toBeVisible();
});

test("a recipe-free snapshot does not inherit detections from an older inspection frame", async ({ page }) => {
    await mockCameraApi(page, false);
    await page.goto("/crystal/cameras/camera-1");
    await page.getByRole("button", { name: "Stop preview", exact: true }).click();
    await expect(page.getByRole("img", { name: "Camera snapshot: Line 1", exact: true })).toBeVisible();
    await expect(page.getByTestId("detection-box")).toHaveCount(0);
    await expect(page.getByText("Latest frame: 7", { exact: true })).toBeVisible();
});

async function mockLiveCameraStream(page: Page) {
    await page.addInitScript((encodedJpeg: string) => {
        const nativeFetch = window.fetch.bind(window);
        let opened = 0;
        let canceled = 0;
        window.fetch = async (input, options) => {
            const url = input instanceof Request ? input.url : String(input);
            if (!url.endsWith("/cameras/camera-1/preview/stream")) return nativeFetch(input, options);
            document.documentElement.dataset.previewStreams = String(++opened);
            const image = Uint8Array.from(atob(encodedJpeg), (character) => character.charCodeAt(0));
            const packet = new Uint8Array(4 + image.length);
            new DataView(packet.buffer).setUint32(0, image.length);
            packet.set(image, 4);
            let timer = 0;
            const body = new ReadableStream<Uint8Array>({
                start(controller) {
                    controller.enqueue(packet);
                    timer = window.setInterval(() => controller.enqueue(packet), 200);
                },
                cancel() {
                    window.clearInterval(timer);
                    document.documentElement.dataset.previewCanceled = String(++canceled);
                },
            });
            return new Response(body, { headers: { "Content-Type": "application/octet-stream" } });
        };
    }, jpeg.toString("base64"));
}

test("app startup connects saved cameras and live inspection shares the existing connection", async ({ page }) => {
    await mockCameraApi(page);
    await mockLiveCameraStream(page);
    await page.goto("/crystal/cameras");
    await expect(page.locator("html")).toHaveAttribute("data-preview-streams", "1");
    await page.getByRole("button", { name: "Live inspection", exact: true }).click();
    await expect(page.getByRole("img", { name: "Camera snapshot: Line 1", exact: true })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-preview-streams", "1");
    await page.getByRole("button", { name: "Stop preview", exact: true }).click();
    await expect(page.locator("html")).toHaveAttribute("data-preview-streams", "1");
    await expect(page.locator("html")).not.toHaveAttribute("data-preview-canceled");
});

test("dashboard renders current stream frames without waiting for saved snapshot polling", async ({ page }) => {
    const mocks = await mockCameraApi(page);
    await mockLiveCameraStream(page);
    await page.route("**/api/v1/crystal/analytics/summary**", (route) =>
        json(route, {
            counts: { total: 0, completed: 0, passed: 0, failed: 0, review: 0, error: 0, pending: 0 },
            series: [],
            recent_attention: [],
            operational_yield_pct: null,
        }),
    );
    await page.route("**/api/v1/crystal/production-readiness", (route) => json(route, { status: "unvalidated" }));
    await page.goto("/dashboard");

    const preview = page.getByRole("img", { name: "Line 1 live preview", exact: true });
    await expect(preview).toBeVisible();
    expect(mocks.previewRequests()).toBe(0);
    const firstFrameUrl = await preview.getAttribute("src");
    await expect.poll(() => preview.getAttribute("src")).not.toBe(firstFrameUrl);
    await expect(page.locator("html")).toHaveAttribute("data-preview-streams", "1");
});
