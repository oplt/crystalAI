import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page, type Route } from "@playwright/test";

const png = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    "base64",
);

const user = {
    id: "user-1",
    email: "vision@example.test",
    full_name: "Vision Tester",
    is_verified: true,
    is_admin: false,
    mfa_enabled: false,
};

const model = {
    id: "m1",
    project_id: "p1",
    name: "surface-detector",
    task_type: "object_detection",
    description: null,
    created_by_id: "user-1",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
};

const inspection = {
    id: "i1",
    project_id: "p1",
    model_version_id: "v1",
    model_version: "1.0.0",
    status: "COMPLETED",
    decision: "FAIL",
    inference_latency_ms: 42.5,
    end_to_end_latency_ms: 55,
    created_at: "2026-01-01T00:00:00Z",
    evidence: {
        storage_key: "evidence.png",
        original_filename: "evidence.png",
        content_type: "image/png",
        checksum: "abc",
    },
};

async function json(route: Route, body: unknown, status = 200) {
    await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

async function mockCrystalApi(page: Page) {
    await page.route("**/api/v1/**", async (route) => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        if (path.endsWith("/auth/me")) return json(route, user);
        if (path.endsWith("/crystal/overview")) {
            return json(route, {
                accessible_project_count: 1,
                project: null,
                projects: [{ id: "p1", name: "Plant" }],
                modules: [],
            });
        }
        if (path.endsWith("/crystal/models/m1")) {
            return json(route, {
                ...model,
                versions: [
                    {
                        id: "v1",
                        model_id: "m1",
                        version: "1.0.0",
                        format: "onnx",
                        storage_key: "model.onnx",
                        checksum: "abc",
                        metadata_json: {},
                        status: "approved",
                        validation_error: null,
                        created_by_id: "user-1",
                        approved_by_id: "user-1",
                        approved_at: "2026-01-01T00:00:00Z",
                        created_at: "2026-01-01T00:00:00Z",
                        updated_at: "2026-01-01T00:00:00Z",
                    },
                ],
            });
        }
        if (path.endsWith("/crystal/models")) return json(route, [model]);
        if (path.endsWith("/crystal/inspections/i1/result")) {
            return json(route, {
                inspection_id: "i1",
                decision: "FAIL",
                detections: [{ class_id: 0, class_name: "Scratch", confidence: 0.94, bbox: [1, 2, 30, 40] }],
                rule_results: [{ rule_type: "max_defects", passed: false, message: "Expected at most 0 defects." }],
                inference_latency_ms: 42.5,
                end_to_end_latency_ms: 55,
            });
        }
        if (path.endsWith("/crystal/inspections/i1/evidence")) {
            return route.fulfill({ status: 200, contentType: "image/png", body: png });
        }
        if (path.endsWith("/crystal/inspections/i1")) return json(route, inspection);
        if (path.endsWith("/crystal/inspections") && request.method() === "POST") {
            return json(route, { ...inspection, status: "QUEUED", decision: null }, 202);
        }
        if (path.endsWith("/crystal/inspections")) return json(route, [inspection]);
        if (path.endsWith("/crystal/inspections/history")) return json(route, { items: [inspection], total: 1 });
        return json(route, { detail: "Not found" }, 404);
    });
}

test("inspection workspace submits evidence and renders the persisted result", async ({ page }) => {
    await mockCrystalApi(page);
    await page.goto("/crystal/inspections/new");

    await expect(page.getByRole("heading", { name: "New inspection", exact: true })).toBeVisible();
    const formAccessibility = await new AxeBuilder({ page })
        .include("main")
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze();
    expect(formAccessibility.violations).toEqual([]);
    await page.getByLabel("Inspection image file").setInputFiles({
        name: "evidence.png",
        mimeType: "image/png",
        buffer: png,
    });
    await page.getByLabel("Approved model version").selectOption("v1");
    await page.getByRole("button", { name: "Start inspection", exact: true }).click();

    await expect(page.getByText("FAIL", { exact: true })).toBeVisible();
    await expect(page.getByText("Scratch", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("42.5 ms", { exact: true })).toBeVisible();
    await expect(page.getByText("Expected at most 0 defects.", { exact: true })).toBeVisible();
});

test("inspection details reflow at mobile width without accessibility violations", async ({ page }) => {
    await mockCrystalApi(page);
    await page.setViewportSize({ width: 320, height: 800 });
    await page.goto("/crystal/inspections/i1");

    await expect(page.getByText("FAIL", { exact: true })).toBeVisible();
    await expect(page.getByRole("img", { name: "Inspection evidence: evidence.png", exact: true })).toBeVisible();
    await expect(page.getByText("Detection visualization with 1 detection", { exact: true })).toBeAttached();
    expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth),
    ).toBe(true);
    const accessibility = await new AxeBuilder({ page })
        .include("main")
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze();
    expect(accessibility.violations).toEqual([]);
});
