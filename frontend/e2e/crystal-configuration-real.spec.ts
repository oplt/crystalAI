import AxeBuilder from "@axe-core/playwright";
import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";
import { constantDetectionModel, inspectionImage } from "./fixtures/crystalConfiguration";

test("station to published recipe, deployment, inspection and persisted history", async ({ page, context }) => {
    test.skip(
        process.env.E2E_CRYSTAL_CONFIGURATION_REAL !== "1",
        "Requires an isolated API, PostgreSQL, Redis and S3 storage.",
    );
    const api = `${process.env.E2E_API_URL}/api/v1`;
    const origin = process.env.E2E_BASE_URL!;
    const email = `config-${randomUUID()}@example.com`;
    const password = "Crystal-config-test-only-45!";
    const signup = await context.request.post(`${api}/auth/sign-up`, {
        data: { email, password, full_name: "Configuration test" },
        headers: { Origin: origin },
    });
    expect(signup).toBeOK();
    const login = await context.request.post(`${api}/auth/sign-in`, {
        data: { email, password },
        headers: { Origin: origin },
    });
    expect(login).toBeOK();
    const csrf = (await context.cookies()).find((cookie) => cookie.name === "crystalai_csrf");
    expect(csrf).toBeDefined();
    const headers = { Origin: origin, "X-CSRF-Token": csrf!.value };
    // Provision and validate a synthetic ONNX fixture through real API endpoints.
    const createModel = await context.request.post(`${api}/crystal/models`, {
        headers,
        data: { name: `E2E-${randomUUID()}`, task_type: "object_detection" },
    });
    expect(createModel).toBeOK();
    const model = await createModel.json();
    const upload = await context.request.post(`${api}/crystal/models/${model.id}/versions`, {
        headers,
        multipart: {
            version: "1",
            format: "onnx",
            metadata: JSON.stringify({
                provider: "onnx",
                input_width: 64,
                input_height: 64,
                output_format: "nms_free",
                class_names: ["fixture-defect"],
            }),
            file: {
                name: "synthetic-test-only.onnx",
                mimeType: "application/octet-stream",
                buffer: constantDetectionModel(),
            },
        },
    });
    expect(upload).toBeOK();
    const version = await upload.json();
    const validated = await context.request.post(`${api}/crystal/model-versions/${version.id}/validate`, { headers });
    expect(validated).toBeOK();
    expect((await validated.json()).status).toBe("ready");
    expect(await context.request.post(`${api}/crystal/model-versions/${version.id}/approve`, { headers })).toBeOK();

    await page.goto("/crystal/stations");
    await page.getByLabel("Name", { exact: true }).fill("E2E station");
    await page.getByLabel("Location").fill("Isolated test line");
    await page.getByRole("button", { name: "Create station", exact: true }).click();
    await expect(page.getByText("E2E station — active", { exact: true })).toBeVisible();

    await page.screenshot({ path: test.info().outputPath("stations.png"), fullPage: true });
    const accessibility = await new AxeBuilder({ page })
        .include("main")
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze();
    expect(accessibility.violations).toEqual([]);

    await page.goto("/crystal/recipes");
    await page.getByLabel("Name", { exact: true }).fill("E2E recipe");
    await page.getByRole("button", { name: "Create recipe", exact: true }).click();
    await expect(page.getByText("E2E recipe — draft", { exact: true })).toBeVisible();
    await page.getByLabel("Version", { exact: true }).fill("1");
    await page.getByLabel("Approved model version").selectOption(version.id);
    await page.getByRole("button", { name: "Create recipe version", exact: true }).click();
    await page.getByRole("button", { name: "Publish 1", exact: true }).click();
    await expect(page.getByText("1 — published", { exact: true })).toBeVisible();

    await page.goto("/crystal/deployments");
    await page.getByLabel("Station", { exact: true }).selectOption({ label: "E2E station" });
    await page.getByLabel("Published recipe version").selectOption({ label: "1" });
    await page.getByRole("button", { name: "Activate deployment", exact: true }).click();
    await expect(page.getByText("E2E station — active", { exact: true })).toBeVisible();

    await page.goto("/crystal/recipes");
    await page
        .getByLabel("Test image for 1")
        .setInputFiles({ name: "fixture.png", mimeType: "image/png", buffer: inspectionImage });
    await page.getByRole("button", { name: "Inspect with 1", exact: true }).click();
    await expect(page).toHaveURL(/\/crystal\/inspections\/[^/]+$/);
    await expect(page.getByText("FAIL", { exact: true }).first()).toBeVisible({ timeout: 30000 });
    await expect(page.getByText("fixture-defect", { exact: true }).first()).toBeVisible();
    const inspectionId = page.url().split("/").at(-1)!;
    await page.goto("/crystal/history");
    await expect(page.locator(`a[href="/crystal/inspections/${inspectionId}"]`).first()).toBeVisible();
    await expect(page.getByText("FAIL", { exact: true }).first()).toBeVisible();
    await page.goto("/crystal/datasets");
    await page.getByLabel("Name", { exact: true }).fill("E2E dataset");
    await page.getByRole("button", { name: "Create dataset", exact: true }).click();
    await expect(page.getByText("E2E dataset", { exact: true }).first()).toBeVisible();
    await page.getByLabel("Class ID", { exact: true }).fill("0");
    await page.getByLabel("Class name", { exact: true }).fill("fixture-defect");
    await page.getByRole("button", { name: "Add class", exact: true }).click();
    await expect(page.getByText("0: fixture-defect", { exact: true })).toBeVisible();
    await page
        .getByLabel("Dataset image", { exact: true })
        .setInputFiles({ name: "fixture.png", mimeType: "image/png", buffer: inspectionImage });
    const uploaded = page.waitForResponse(
        (response) => response.url().endsWith("/items") && response.request().method() === "POST",
    );
    await page.getByRole("button", { name: "Upload dataset image", exact: true }).click();
    expect((await uploaded).ok()).toBeTruthy();
    await page.getByLabel("Dataset version", { exact: true }).fill("1");
    await page.getByRole("button", { name: "Create dataset version", exact: true }).click();
    await page.getByRole("button", { name: "Publish dataset 1", exact: true }).click();
    await expect(page.getByText("1 — published", { exact: true })).toBeVisible();
    await page.setViewportSize({ width: 390, height: 844 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({ path: test.info().outputPath("dataset-mobile.png"), fullPage: true });
    const mobileAccessibility = await new AxeBuilder({ page })
        .include("main")
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze();
    expect(mobileAccessibility.violations).toEqual([]);
});
