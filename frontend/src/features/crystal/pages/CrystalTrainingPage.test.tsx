import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { crystalApi, type CrystalTrainingJob, type CrystalDatasetVersion } from "@/api/crystal";
import CrystalTrainingPage from "./CrystalTrainingPage";

const job: CrystalTrainingJob = {
    id: "job-1",
    name: "Bottle anomaly",
    provider: "external",
    status: "waiting_import",
    dataset_version_id: "version-1",
    dataset_snapshot_json: { task_type: "anomaly" },
    dataset_checksum: "a".repeat(64),
    model_id: null,
    model_version_id: null,
    config_json: { base_model: "crystal_conv_autoencoder", image_size: 64 },
    progress: 0,
    current_epoch: 0,
    total_epochs: 10,
    metrics_json: {},
    evaluation_json: {},
    logs_json: [],
    export_storage_key: "crystal/training/job-1/external-import.zip",
    export_checksum: "b".repeat(64),
    portable_export_json: {},
    error_message: null,
    cancel_requested: false,
    created_by_id: "user",
    created_at: "2026-12-29T00:00:00Z",
    started_at: null,
    completed_at: null,
};
const version: CrystalDatasetVersion = {
    id: "version-1",
    dataset_id: "dataset-1",
    version: "bottle-v1",
    status: "published",
    train_count: 176,
    validation_count: 33,
    test_count: 83,
    checksum: "a".repeat(64),
    manifest_json: { task_type: "anomaly" },
    created_by_id: "user",
    created_at: "2026-12-29T00:00:00Z",
    published_at: "2026-12-29T00:00:00Z",
    published_by_id: "user",
    validation_error: null,
};
const providers = {
    external: {
        enabled: true,
        ready: true,
        reason: "Run the downloaded package externally.",
        supported_tasks: ["object_detection", "anomaly"] as ("object_detection" | "anomaly")[],
        base_models: ["yolo26n.pt", "crystal_conv_autoencoder", "efficientad", "patchcore"],
        devices: ["cpu", "cuda:0"],
    },
    local: {
        enabled: false,
        ready: false,
        reason: "No healthy worker.",
        supported_tasks: ["object_detection", "anomaly"] as ("object_detection" | "anomaly")[],
        base_models: [],
        devices: [],
    },
};

function mount(path = "/crystal/training") {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[path]}>
                <CrystalTrainingPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
    return client;
}
beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(crystalApi, "overview").mockResolvedValue({
        role: "editor",
        modules: [{ key: "training", available: true, providers }],
    });
    vi.spyOn(crystalApi, "listTrainingJobs").mockResolvedValue([job]);
    vi.spyOn(crystalApi, "listDatasets").mockResolvedValue([
        {
            id: "dataset-1",
            name: "bottle",
            description: null,
            created_at: "2026-12-29T00:00:00Z",
            updated_at: "2026-12-29T00:00:00Z",
            created_by_id: "user",
        },
    ]);
    vi.spyOn(crystalApi, "listDatasetVersions").mockResolvedValue([version]);
});

it("puts jobs first and keeps creation and import fields out of the list", async () => {
    mount();
    const table = await screen.findByRole("table", { name: "Training jobs" });
    expect(within(table).getByText("Awaiting import")).toBeInTheDocument();
    expect(screen.queryByLabelText("Job name")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("ONNX model artifact")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Previous page" })).not.toBeInTheDocument();
    expect(crystalApi.listDatasets).not.toHaveBeenCalled();
});

it("opens a job workspace with download and import as explicit next steps", async () => {
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "View Bottle anomaly" }));
    expect(await screen.findByRole("heading", { name: "Bottle anomaly" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download training package" })).toBeInTheDocument();
    expect(screen.queryByLabelText("ONNX model artifact")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Import result" }));
    const dialog = screen.getByRole("dialog", { name: "Import result" });
    expect(within(dialog).getByLabelText("ONNX model artifact")).toBeRequired();
    expect(within(dialog).getByLabelText("Calibration metadata JSON")).toBeRequired();
    expect(within(dialog).queryByLabelText("mAP50")).not.toBeInTheDocument();
});

it("creates an anomaly package from a named published version with compatible models", async () => {
    const create = vi.spyOn(crystalApi, "createTrainingJob").mockResolvedValue(job);
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
    const dialog = screen.getByRole("dialog", { name: "New training job" });
    expect(await within(dialog).findByRole("option", { name: "bottle-v1" })).toBeInTheDocument();
    const provider = within(dialog).getByLabelText("Execution provider");
    expect(within(provider).queryByRole("option", { name: "Choose…" })).not.toBeInTheDocument();
    expect(provider).toHaveValue("external");
    const base = within(dialog).getByLabelText("Base model");
    expect(within(base).queryByRole("option", { name: "Choose…" })).not.toBeInTheDocument();
    expect(base).toHaveValue("crystal_conv_autoencoder");
    expect(within(dialog).queryByRole("option", { name: "yolo26n.pt" })).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText("Image size")).toHaveValue(64);
    expect(within(dialog).queryByLabelText("Idempotency key")).not.toBeInTheDocument();
    expect(within(dialog).getByText("Training: 176")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Job name"), "Bottle anomaly");
    fireEvent.submit(within(dialog).getByRole("form", { name: "Create training package" }));
    await waitFor(() =>
        expect(create).toHaveBeenCalledWith(
            expect.objectContaining({
                dataset_version_id: "version-1",
                base_model: "crystal_conv_autoencoder",
                image_size: 64,
                provider: "external",
                idempotency_key: expect.any(String),
            }),
        ),
    );
    expect(await screen.findByRole("heading", { name: "Bottle anomaly" })).toBeInTheDocument();
});

it("blocks creation when the dataset has no published supported versions", async () => {
    vi.mocked(crystalApi.listDatasetVersions).mockResolvedValue([{ ...version, status: "validated" }]);
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
    expect(await screen.findByText(/No published detection or anomaly versions/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create training package" })).toBeDisabled();
});

it("offers EfficientAD and PatchCore for anomaly snapshots", async () => {
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
    await screen.findByRole("option", { name: "bottle-v1" });
    const base = screen.getByLabelText("Base model");
    expect(within(base).getByRole("option", { name: "EfficientAD" })).toBeInTheDocument();
    expect(within(base).getByRole("option", { name: "PatchCore" })).toBeInTheDocument();
    await userEvent.selectOptions(base, "efficientad");
    expect(screen.getByLabelText("Image size")).toHaveValue(256);
    await userEvent.selectOptions(base, "patchcore");
    expect(screen.queryByLabelText("Training steps")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Image size")).toHaveValue(256);
});

it("shows reported metrics without presenting them as independently verified", async () => {
    vi.mocked(crystalApi.listTrainingJobs).mockResolvedValue([
        {
            ...job,
            status: "completed",
            evaluation_json: { precision: 0.9, recall: 0.8, f1: 0.85, accuracy: 0.9, origin: "external_unverified" },
            model_version_id: "model-version",
        },
    ]);
    mount("/crystal/training?job=job-1");
    expect(await screen.findByText("Externally reported metrics")).toBeInTheDocument();
    expect(screen.getByText(/not independently verified/)).toBeInTheDocument();
    expect(screen.getByText("85.0%")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Import result" })).not.toBeInTheDocument();
});

it("switches between metrics, logs and configuration tabs in a job workspace", async () => {
    vi.mocked(crystalApi.listTrainingJobs).mockResolvedValue([
        {
            ...job,
            status: "completed",
            evaluation_json: { precision: 0.9 },
            logs_json: ["epoch 1 complete"],
            config_json: { base_model: "crystal_conv_autoencoder", image_size: 64 },
            seed: 7,
        },
    ]);
    mount("/crystal/training?job=job-1");

    expect(await screen.findByRole("tab", { name: "Held-out test metrics" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Precision")).toBeInTheDocument();
    expect(screen.queryByText("epoch 1 complete")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Training logs" }));
    expect(screen.getByText("epoch 1 complete")).toBeInTheDocument();
    expect(screen.queryByText("Precision")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Configuration and provenance" }));
    expect(screen.getByText("Base model")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(screen.queryByText("epoch 1 complete")).not.toBeInTheDocument();
});

it("keeps viewer access read-only in a job workspace", async () => {
    vi.mocked(crystalApi.overview).mockResolvedValue({
        role: "viewer",
        modules: [{ key: "training", available: true, providers }],
    });
    mount("/crystal/training?job=job-1");
    await screen.findByRole("heading", { name: "Bottle anomaly" });
    expect(screen.queryByRole("button", { name: "New training job" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Import result" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel job" })).not.toBeInTheDocument();
});

it("keeps local training available for a ready worker with compatible checkpoints", async () => {
    vi.mocked(crystalApi.overview).mockResolvedValue({
        role: "editor",
        modules: [
            {
                key: "training",
                available: true,
                providers: {
                    ...providers,
                    local: {
                        ...providers.local,
                        enabled: true,
                        ready: true,
                        base_models: ["yolo26n.pt"],
                        devices: ["cpu"],
                    },
                },
            },
        ],
    });
    vi.mocked(crystalApi.listDatasetVersions).mockResolvedValue([
        { ...version, manifest_json: { task_type: "detection" } },
    ]);
    const create = vi
        .spyOn(crystalApi, "createTrainingJob")
        .mockResolvedValue({ ...job, provider: "local", status: "queued" });
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
    await screen.findByRole("option", { name: "bottle-v1" });
    await userEvent.selectOptions(screen.getByLabelText("Execution provider"), "local");
    expect(screen.getByLabelText("Base model")).toHaveValue("yolo26n.pt");
    expect(screen.getByLabelText("Image size")).toHaveValue(640);
    await userEvent.type(screen.getByLabelText("Job name"), "Bottle detector");
    fireEvent.submit(screen.getByRole("form", { name: "Start training" }));
    await waitFor(() =>
        expect(create).toHaveBeenCalledWith(
            expect.objectContaining({ provider: "local", base_model: "yolo26n.pt", device: "cpu" }),
        ),
    );
});

it("reuses the automatic request key when retrying a failed submission", async () => {
    const create = vi
        .spyOn(crystalApi, "createTrainingJob")
        .mockRejectedValueOnce(new Error("Temporarily unavailable"))
        .mockResolvedValueOnce(job);
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
    await screen.findByRole("option", { name: "bottle-v1" });
    await userEvent.type(screen.getByLabelText("Job name"), "Bottle anomaly");
    fireEvent.submit(screen.getByRole("form", { name: "Create training package" }));
    await screen.findByRole("alert");
    fireEvent.submit(screen.getByRole("form", { name: "Create training package" }));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
    expect(create.mock.calls[1][0].idempotency_key).toBe(create.mock.calls[0][0].idempotency_key);
});

it("shows all execution providers even when none report ready", async () => {
    vi.mocked(crystalApi.overview).mockResolvedValue({
        role: "editor",
        modules: [
            {
                key: "training",
                available: true,
                providers: {
                    external: { ...providers.external, enabled: false, ready: false },
                    local: { ...providers.local, enabled: false, ready: false },
                },
            },
        ],
    });
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
    const field = screen.getByLabelText("Execution provider");
    expect(field).toBeEnabled();
    for (const name of ["Local training", "External training", "Kaggle (GPU)", "Google Colab (GPU notebook)"]) {
        expect(within(field).getByRole("option", { name })).toBeInTheDocument();
    }
});

it("shows a disabled base model field when no compatible model is available", async () => {
    vi.mocked(crystalApi.overview).mockResolvedValue({
        role: "editor",
        modules: [
            {
                key: "training",
                available: true,
                providers: {
                    ...providers,
                    external: { ...providers.external, base_models: [] },
                },
            },
        ],
    });
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
    await screen.findByRole("option", { name: "bottle-v1" });
    const field = screen.getByLabelText("Base model");
    expect(field).toBeDisabled();
    expect(within(field).getByRole("option", { name: "No compatible base models" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create training package" })).toBeDisabled();
});
