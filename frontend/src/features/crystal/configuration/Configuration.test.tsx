import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { ApiError } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import CrystalStationsPage from "../pages/CrystalStationsPage";
import CrystalDeploymentsPage from "../pages/CrystalDeploymentsPage";
import CrystalTrainingPage from "../pages/CrystalTrainingPage";
import CrystalIndustrialIntegrationsPage from "../pages/CrystalIndustrialIntegrationsPage";
import CrystalCalibrationsPage from "../pages/CrystalCalibrationsPage";
import { OperationForm, ResourceFields } from "./OperationForm";
import { resourceSchema } from "./validation";
import { ResourceList } from "./ResourceView";
import { DatasetImages } from "./DatasetImages";

function mount(children: React.ReactNode) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    return {
        client,
        ...render(
            <QueryClientProvider client={client}>
                <MemoryRouter>{children}</MemoryRouter>
            </QueryClientProvider>,
        ),
    };
}
const forbidden = new ApiError({ status: 403, detail: "Forbidden", fieldErrors: {} });
const trainingJobFixture = {
    id: "job-1",
    dataset_version_id: "dv-1",
    model_id: null,
    model_version_id: null,
    name: "Nightly detector",
    provider: "local",
    status: "running",
    config_json: {},
    progress: 0.4,
    current_epoch: 2,
    total_epochs: 5,
    metrics_json: {},
    logs_json: [],
    export_storage_key: null,
    export_checksum: null,
    portable_export_json: {},
    error_message: null,
    cancel_requested: false,
    created_by_id: "user",
    created_at: "2026-12-26T00:00:00Z",
    started_at: "2026-12-26T00:00:01Z",
    completed_at: null,
    dataset_checksum: "a".repeat(64),
    dataset_snapshot_json: {},
    evaluation_json: {},
    dependency_versions_json: {},
    seed: 42,
    timeout_seconds: 1800,
    max_items: 10000,
};

beforeEach(() => vi.restoreAllMocks());

describe("configuration mutations", () => {
    it("uses server-provided training bases including YOLO26 and the anomaly trainer", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({
            role: "editor",
            modules: [
                {
                    key: "training",
                    available: true,
                    providers: {
                        external: {
                            enabled: true,
                            ready: true,
                            reason: "Ready",
                            supported_tasks: ["object_detection", "anomaly"],
                            base_models: ["yolo26n.pt", "crystal_conv_autoencoder"],
                            devices: ["cpu"],
                        },
                    },
                },
            ],
        });
        vi.spyOn(crystalApi, "listTrainingJobs").mockResolvedValue([]);
        vi.spyOn(crystalApi, "listDatasets").mockResolvedValue([
            {
                id: "dataset",
                name: "Inspection dataset",
                description: null,
                created_by_id: "user",
                created_at: "2026-12-29T00:00:00Z",
                updated_at: "2026-12-29T00:00:00Z",
            },
        ]);
        const datasetVersion = {
            dataset_id: "dataset",
            version: "v1",
            status: "published",
            train_count: 176,
            validation_count: 33,
            test_count: 83,
            checksum: "a".repeat(64),
            created_at: "2026-12-29T00:00:00Z",
            created_by_id: "user",
            published_at: "2026-12-29T00:00:00Z",
            published_by_id: "user",
            validation_error: null,
        };
        vi.spyOn(crystalApi, "listDatasetVersions").mockResolvedValue([
            { ...datasetVersion, id: "detection-version", manifest_json: { task_type: "detection" } },
            { ...datasetVersion, id: "mvtec-version", version: "bottle-v1", manifest_json: { task_type: "anomaly" } },
        ]);
        const create = vi.spyOn(crystalApi, "createTrainingJob").mockResolvedValue(trainingJobFixture);
        mount(<CrystalTrainingPage />);
        await userEvent.click(await screen.findByRole("button", { name: "New training job" }));
        const base = await screen.findByLabelText("Base model");
        await waitFor(() => expect(base).toHaveValue("yolo26n.pt"));
        await userEvent.selectOptions(screen.getByLabelText("Published dataset version"), "mvtec-version");
        expect(base).toHaveValue("crystal_conv_autoencoder");
        expect(screen.getByLabelText("Image size")).toHaveValue(64);
        await userEvent.type(screen.getByLabelText("Job name"), "Bottle anomaly");
        fireEvent.submit(screen.getByRole("form", { name: "Create training package" }));
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith(
                expect.objectContaining({
                    base_model: "crystal_conv_autoencoder",
                    image_size: 64,
                    dataset_version_id: "mvtec-version",
                }),
            ),
        );
    });

    it("imports anomaly metrics and calibration metadata without requiring detection metrics", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({
            role: "editor",
            modules: [{ key: "training", available: true }],
        });
        vi.spyOn(crystalApi, "listTrainingJobs").mockResolvedValue([
            {
                ...trainingJobFixture,
                provider: "external",
                status: "waiting_import",
                dataset_snapshot_json: { task_type: "anomaly" },
            },
        ]);
        const importJob = vi.spyOn(crystalApi, "importTrainingJob").mockResolvedValue(trainingJobFixture);
        mount(<CrystalTrainingPage />);
        await userEvent.click(await screen.findByRole("button", { name: "View Nightly detector" }));
        await userEvent.click(screen.getByRole("button", { name: "Import result" }));
        const file = new File(["model"], "score.onnx", { type: "application/octet-stream" });
        await userEvent.upload(await screen.findByLabelText("ONNX model artifact"), file);
        expect(screen.queryByLabelText("mAP50")).not.toBeInTheDocument();
        for (const label of ["Precision", "Recall", "F1", "Accuracy"]) {
            fireEvent.change(screen.getByLabelText(label), { target: { value: "0.8" } });
        }
        fireEvent.change(screen.getByLabelText("Calibration metadata JSON"), {
            target: { value: '{"task":"anomaly"}' },
        });
        fireEvent.submit(screen.getByRole("form", { name: "Import model for Nightly detector" }));
        await waitFor(() =>
            expect(importJob).toHaveBeenCalledWith(
                expect.objectContaining({
                    file,
                    evaluation: { precision: 0.8, recall: 0.8, f1: 0.8, accuracy: 0.8 },
                    metadata: { task: "anomaly" },
                }),
            ),
        );
    });
    it("requires a production run with a dataset image", async () => {
        vi.spyOn(crystalApi, "listDatasetItems").mockResolvedValue([]);
        vi.spyOn(crystalApi, "listDatasetVersions").mockResolvedValue([]);
        mount(<DatasetImages datasetId="dataset" />);
        await userEvent.click(await screen.findByRole("button", { name: "Upload image" }));
        expect(screen.getByLabelText("Production run")).toBeRequired();
        expect(screen.getByText(/same ID/)).toBeInTheDocument();
    });

    it("validates trimmed names before sending a request", async () => {
        const save = vi.fn();
        mount(
            <OperationForm schema={resourceSchema} mutationFn={save} invalidate={[]} label="Save">
                <ResourceFields />
            </OperationForm>,
        );
        fireEvent.change(screen.getByLabelText("Name"), { target: { value: "   " } });
        fireEvent.submit(screen.getByRole("form", { name: "Save" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Name is required");
        expect(save).not.toHaveBeenCalled();
    });

    it("prevents duplicate submissions while pending", async () => {
        let complete: (() => void) | undefined;
        const save = vi.fn(
            () =>
                new Promise<void>((resolve) => {
                    complete = resolve;
                }),
        );
        mount(
            <OperationForm schema={resourceSchema} mutationFn={save} invalidate={[]} label="Save">
                <ResourceFields />
            </OperationForm>,
        );
        await userEvent.type(screen.getByLabelText("Name"), "Station");
        await userEvent.click(screen.getByRole("button", { name: "Save" }));
        expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
        fireEvent.submit(screen.getByRole("form", { name: "Save" }));
        expect(save).toHaveBeenCalledTimes(1);
        complete?.();
        await screen.findByText("Saved.");
    });

    it("shows permission errors and prevents repeated forbidden writes", async () => {
        const save = vi.fn().mockRejectedValue(forbidden);
        mount(
            <OperationForm schema={resourceSchema} mutationFn={save} invalidate={[]} label="Save">
                <ResourceFields />
            </OperationForm>,
        );
        await userEvent.type(screen.getByLabelText("Name"), "Station");
        await userEvent.click(screen.getByRole("button", { name: "Save" }));
        await screen.findByText("Permission denied");
        expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
        fireEvent.submit(screen.getByRole("form", { name: "Save" }));
        expect(save).toHaveBeenCalledTimes(1);
    });

    it("preserves input on a server failure and allows retry", async () => {
        const save = vi
            .fn()
            .mockRejectedValueOnce(new ApiError({ status: 409, detail: "Name already exists.", fieldErrors: {} }))
            .mockResolvedValue({});
        mount(
            <OperationForm schema={resourceSchema} mutationFn={save} invalidate={[]} label="Save">
                <ResourceFields />
            </OperationForm>,
        );
        await userEvent.type(screen.getByLabelText("Name"), "Station");
        await userEvent.click(screen.getByRole("button", { name: "Save" }));
        await screen.findByText("Name already exists.");
        expect(screen.getByLabelText("Name")).toHaveValue("Station");
        await userEvent.click(screen.getByRole("button", { name: "Save" }));
        await screen.findByText("Saved.");
        expect(save).toHaveBeenCalledTimes(2);
    });

    it("creates a station and invalidates the displayed collection", async () => {
        const station = {
            id: "station",
            name: "Line A",
            description: "",
            location: "Factory",
            status: "active",
            created_by_id: "user",
            created_at: "",
            updated_at: "",
        };
        vi.spyOn(crystalApi, "listStations").mockResolvedValueOnce([]).mockResolvedValue([station]);
        const save = vi.spyOn(crystalApi, "createStation").mockResolvedValue(station);
        const { client } = mount(<CrystalStationsPage />);
        await userEvent.click(await screen.findByRole("button", { name: "Add station" }));
        await userEvent.type(await screen.findByLabelText("Name"), "Line A");
        await userEvent.type(screen.getByLabelText("Location"), "Factory");
        await userEvent.click(screen.getByRole("button", { name: "Create station" }));
        await screen.findByText("Line A");
        expect(save).toHaveBeenCalledWith({ name: "Line A", description: "", location: "Factory" }, expect.anything());
        expect(client.getQueryData(queryKeys.crystal.stations())).toEqual([station]);
    });

    it("edits a station from the list", async () => {
        const station = {
            id: "station",
            name: "Line A",
            description: "",
            location: "Factory",
            status: "active",
            created_by_id: "user",
            created_at: "",
            updated_at: "",
        };
        vi.spyOn(crystalApi, "listStations").mockResolvedValue([station]);
        const update = vi.spyOn(crystalApi, "updateStation").mockResolvedValue({ ...station, status: "maintenance" });
        mount(<CrystalStationsPage />);
        expect(await screen.findByRole("columnheader", { name: "Station name" })).toBeInTheDocument();
        await userEvent.click(await screen.findByRole("button", { name: "Edit Line A" }));
        await userEvent.selectOptions(await screen.findByLabelText("Status"), "maintenance");
        await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
        await waitFor(() =>
            expect(update).toHaveBeenCalledWith("station", {
                name: "Line A",
                location: "Factory",
                description: "",
                status: "maintenance",
            }),
        );
    });

    it("does not render a write form when the collection is forbidden", async () => {
        vi.spyOn(crystalApi, "listStations").mockRejectedValue(forbidden);
        mount(<CrystalStationsPage />);
        await screen.findByText("Permission denied");
        expect(screen.queryByRole("button", { name: "Create station" })).not.toBeInTheDocument();
    });
});

describe("unavailable operations and pagination", () => {
    it("explains why activation is unavailable when there are no stations", async () => {
        vi.spyOn(crystalApi, "listDeployments").mockResolvedValue([]);
        vi.spyOn(crystalApi, "listStations").mockResolvedValue([]);
        vi.spyOn(crystalApi, "listRecipes").mockResolvedValue([]);
        mount(<CrystalDeploymentsPage />);
        expect(await screen.findByText("Create a station before activation.")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Activate deployment" })).toBeDisabled();
    });

    it("keeps training disabled without fetching training data when capability is disabled", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({
            role: "editor",
            modules: [
                {
                    key: "training",
                    available: false,
                    state: "disabled",
                    eligible_for_production: false,
                    reason: "Training is disabled by operator policy.",
                },
            ],
        });
        const list = vi.spyOn(crystalApi, "listTrainingJobs");
        mount(<CrystalTrainingPage />);
        expect(await screen.findByText("Training is disabled by operator policy.")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Start training" })).toBeDisabled();
        expect(list).not.toHaveBeenCalled();
    });

    it("renders training jobs and allows cancelling an active job when enabled", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({
            role: "editor",
            modules: [
                {
                    key: "training",
                    available: true,
                    state: "available",
                    eligible_for_production: false,
                    reason: "Isolated trainer configured.",
                },
            ],
        });
        vi.spyOn(crystalApi, "listTrainingJobs").mockResolvedValue([trainingJobFixture]);
        const cancel = vi.spyOn(crystalApi, "cancelTrainingJob").mockResolvedValue({} as never);
        mount(<CrystalTrainingPage />);
        expect(await screen.findByText("Nightly detector")).toBeInTheDocument();
        expect(screen.getByText("Not production eligible")).toBeInTheDocument();
        await userEvent.click(screen.getByRole("button", { name: "View Nightly detector" }));
        await userEvent.click(screen.getByRole("button", { name: "Cancel job" }));
        await waitFor(() => expect(cancel).toHaveBeenCalledWith("job-1"));
    });

    it("does not offer training writes to a viewer", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({
            role: "viewer",
            modules: [
                {
                    key: "training",
                    available: true,
                    state: "degraded",
                    eligible_for_production: false,
                    reason: "External import is available.",
                },
            ],
        });
        vi.spyOn(crystalApi, "listTrainingJobs").mockResolvedValue([]);
        const create = vi.spyOn(crystalApi, "createTrainingJob");
        mount(<CrystalTrainingPage />);
        expect(await screen.findByText(/No training jobs submitted yet/)).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Start training" })).not.toBeInTheDocument();
        expect(create).not.toHaveBeenCalled();
    });

    it("imports an external model with its dataset checksum and held-out metrics", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({
            role: "editor",
            modules: [
                {
                    key: "training",
                    available: true,
                    state: "degraded",
                    eligible_for_production: false,
                    reason: "External import is available.",
                },
            ],
        });
        vi.spyOn(crystalApi, "listTrainingJobs").mockResolvedValue([
            { ...trainingJobFixture, provider: "external", status: "waiting_import" },
        ]);
        const importJob = vi.spyOn(crystalApi, "importTrainingJob").mockResolvedValue({
            ...trainingJobFixture,
            provider: "external",
            status: "completed",
        });
        mount(<CrystalTrainingPage />);
        await userEvent.click(await screen.findByRole("button", { name: "View Nightly detector" }));
        await userEvent.click(screen.getByRole("button", { name: "Import result" }));
        const file = new File(["model"], "model.onnx", { type: "application/octet-stream" });
        await userEvent.upload(await screen.findByLabelText("ONNX model artifact"), file);
        for (const [label, value] of [
            ["mAP50", "0.8"],
            ["mAP50–95", "0.7"],
            ["Precision", "0.9"],
            ["Recall", "0.6"],
        ]) {
            await userEvent.type(screen.getByLabelText(label), value);
        }
        const importForm = screen.getByRole("form", { name: "Import model for Nightly detector" });
        fireEvent.submit(importForm);
        await waitFor(() =>
            expect(importJob).toHaveBeenCalledWith({
                jobId: "job-1",
                file,
                datasetChecksum: "a".repeat(64),
                evaluation: { map50: 0.8, map50_95: 0.7, precision: 0.9, recall: 0.6 },
                modelName: "",
                version: "",
            }),
        );
    });

    it("shows calibration lineage and hides review actions from a viewer", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({ role: "viewer", modules: [] });
        vi.spyOn(crystalApi, "listStations").mockResolvedValue([]);
        vi.spyOn(crystalApi, "listCalibrations").mockResolvedValue([
            {
                id: "cal-1",
                version: "v1",
                station_id: "station-1",
                camera_id: null,
                lens_id: null,
                geometry: {},
                uncertainty: {},
                status: "uploaded",
                checksum: "a".repeat(64),
                notes: null,
                approval_notes: null,
                created_by_id: "user-1",
                approved_by_id: null,
                created_at: "2026-12-26T00:00:00Z",
                approved_at: null,
                updated_at: "2026-12-26T00:00:00Z",
            },
        ]);
        mount(<CrystalCalibrationsPage />);
        expect(await screen.findByText("v1")).toBeInTheDocument();
        expect(screen.getByText(/Checksum:/)).toHaveTextContent("a".repeat(64));
        expect(screen.queryByRole("button", { name: "Register calibration" })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /Review calibration/ })).not.toBeInTheDocument();
    });

    it("registers calibrated geometry and uncertainty from an editor form", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({ role: "editor", modules: [] });
        vi.spyOn(crystalApi, "listStations").mockResolvedValue([
            {
                id: "station-1",
                name: "Line A",
                description: "",
                location: "Factory",
                status: "active",
                created_by_id: "user",
                created_at: "",
                updated_at: "",
            },
        ]);
        vi.spyOn(crystalApi, "listCalibrations").mockResolvedValue([]);
        const create = vi.spyOn(crystalApi, "createCalibration").mockResolvedValue({} as never);
        mount(<CrystalCalibrationsPage />);
        const form = await screen.findByRole("form", { name: "Register calibration" });
        fireEvent.change(screen.getByLabelText("Version"), { target: { value: "v1" } });
        fireEvent.change(screen.getByLabelText("Station"), { target: { value: "station-1" } });
        for (const [label, value] of [
            ["Focal length (mm)", "12"],
            ["Pixel size (mm)", "0.004"],
            ["Working distance (mm)", "250"],
            ["Principal point X (px)", "320"],
            ["Principal point Y (px)", "240"],
            ["Image width (px)", "640"],
            ["Image height (px)", "480"],
            ["Scale uncertainty (0–1)", "0.01"],
            ["Translation uncertainty (mm)", "0.2"],
            ["Angular uncertainty (degrees)", "0.5"],
            ["Coverage probability (0–1)", "0.95"],
        ])
            fireEvent.change(screen.getByLabelText(label), { target: { value } });
        fireEvent.submit(form);
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith(
                expect.objectContaining({
                    version: "v1",
                    station_id: "station-1",
                    geometry: expect.objectContaining({ focal_length_mm: 12, principal_point_px: [320, 240] }),
                    uncertainty: expect.objectContaining({ coverage_probability: 0.95 }),
                }),
                expect.anything(),
            ),
        );
    });

    it("distinguishes CONFIG_VALID, connected, and acknowledged PLC states without offering PLC tests", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({ role: "editor", modules: [] });
        vi.spyOn(crystalApi, "listIndustrialIntegrations").mockResolvedValue([
            {
                id: "plc-1",
                name: "PLC Unack",
                protocol: "opcua",
                status: "connected",
                endpoint: "opc.tcp://unreachable:4840",
                station_id: null,
                node_mappings_json: {},
                handshake_json: {},
                timeout_settings_json: {},
                last_error: null,
                last_tested_at: null,
                last_heartbeat_at: null,
                last_report_at: null,
                created_by_id: "user",
                created_at: "",
                updated_at: "",
            },
            {
                id: "plc-2",
                name: "PLC Config",
                protocol: "opcua",
                status: "CONFIG_VALID",
                endpoint: "opc.tcp://config-only:4840",
                station_id: null,
                node_mappings_json: {},
                handshake_json: {},
                timeout_settings_json: {},
                last_error: null,
                last_tested_at: null,
                last_heartbeat_at: null,
                last_report_at: null,
                created_by_id: "user",
                created_at: "",
                updated_at: "",
            },
            {
                id: "plc-3",
                name: "PLC Acked",
                protocol: "opcua",
                status: "connected",
                endpoint: "opc.tcp://sim:4840",
                station_id: null,
                node_mappings_json: {},
                handshake_json: {},
                timeout_settings_json: {},
                last_error: null,
                last_tested_at: null,
                last_heartbeat_at: null,
                last_report_at: null,
                created_by_id: "user",
                created_at: "",
                updated_at: "",
            },
        ]);
        const deliveries = vi.spyOn(crystalApi, "listIndustrialDeliveries").mockImplementation(async (id) =>
            id === "plc-3"
                ? [
                      {
                          id: "delivery-1",
                          trigger_id: "trigger-1",
                          delivery_key: "key-1",
                          status: "acknowledged",
                          attempt_count: 1,
                          delivered_at: "2026-12-26T00:00:00Z",
                          acknowledged_at: "2026-12-26T00:00:01Z",
                          created_at: "2026-12-26T00:00:00Z",
                          last_error: null,
                          next_attempt_at: null,
                          payload_json: {},
                          ack_source: "downstream",
                          acknowledged_by_id: null,
                          ack_reason: null,
                      },
                  ]
                : [],
        );
        const testConnection = vi.spyOn(crystalApi, "testIndustrialIntegration");
        mount(<CrystalIndustrialIntegrationsPage />);
        expect((await screen.findAllByText("Connected")).length).toBe(2);
        expect(screen.getByText("CONFIG_VALID")).toBeInTheDocument();
        expect(await screen.findByText(/Downstream ACK observed for delivery delivery-1/)).toBeInTheDocument();
        expect(deliveries).not.toHaveBeenCalledWith("plc-2", expect.anything());
        expect(screen.getByRole("button", { name: "Connect PLC" })).toBeDisabled();
        expect(screen.queryByRole("button", { name: /Test webhook/ })).not.toBeInTheDocument();
        expect(testConnection).not.toHaveBeenCalled();
    });

    it("labels manual override and legacy ACKs separately from downstream ACKs", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({ role: "viewer", modules: [] });
        vi.spyOn(crystalApi, "listIndustrialIntegrations").mockResolvedValue([
            {
                id: "mqtt-manual",
                name: "Manual broker",
                protocol: "mqtt",
                status: "connected",
                endpoint: "mqtts://broker.local:8883",
                station_id: null,
                node_mappings_json: {},
                handshake_json: {},
                timeout_settings_json: {},
                last_error: null,
                last_tested_at: null,
                last_heartbeat_at: null,
                last_report_at: null,
                created_by_id: "user",
                created_at: "",
                updated_at: "",
            },
            {
                id: "mqtt-legacy",
                name: "Legacy broker",
                protocol: "mqtt",
                status: "connected",
                endpoint: "mqtts://broker.local:8883",
                station_id: null,
                node_mappings_json: {},
                handshake_json: {},
                timeout_settings_json: {},
                last_error: null,
                last_tested_at: null,
                last_heartbeat_at: null,
                last_report_at: null,
                created_by_id: "user",
                created_at: "",
                updated_at: "",
            },
        ]);
        vi.spyOn(crystalApi, "listIndustrialDeliveries").mockImplementation(async (id) =>
            id === "mqtt-manual"
                ? [
                      {
                          id: "delivery-manual",
                          trigger_id: "trigger-1",
                          delivery_key: "key-1",
                          status: "acknowledged",
                          attempt_count: 1,
                          delivered_at: "2026-12-26T00:00:00Z",
                          acknowledged_at: "2026-12-26T00:00:01Z",
                          created_at: "2026-12-26T00:00:00Z",
                          last_error: null,
                          next_attempt_at: null,
                          payload_json: {},
                          ack_source: "manual",
                          acknowledged_by_id: "operator-1",
                          ack_reason: "Confirmed on HMI",
                      },
                  ]
                : [
                      {
                          id: "delivery-legacy",
                          trigger_id: "trigger-2",
                          delivery_key: "key-2",
                          status: "acknowledged",
                          attempt_count: 1,
                          delivered_at: "2026-12-26T00:00:00Z",
                          acknowledged_at: "2026-12-26T00:00:02Z",
                          created_at: "2026-12-26T00:00:00Z",
                          last_error: null,
                          next_attempt_at: null,
                          payload_json: {},
                          ack_source: null,
                          acknowledged_by_id: null,
                          ack_reason: null,
                      },
                  ],
        );
        mount(<CrystalIndustrialIntegrationsPage />);
        expect(
            await screen.findByText(/Manual override ACK recorded for delivery delivery-manual/),
        ).toBeInTheDocument();
        expect(screen.getByText(/by operator-1/)).toBeInTheDocument();
        expect(screen.getByText(/Reason: Confirmed on HMI/)).toBeInTheDocument();
        expect(
            await screen.findByText(/ACK recorded for delivery delivery-legacy.*legacy record; source unknown/),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Downstream ACK observed/)).not.toBeInTheDocument();
    });

    it("labels stale MQTT evidence as historical rather than current connectivity", async () => {
        vi.spyOn(crystalApi, "overview").mockResolvedValue({ role: "viewer", modules: [] });
        vi.spyOn(crystalApi, "listIndustrialIntegrations").mockResolvedValue([
            {
                id: "mqtt-stale",
                name: "Stale broker",
                protocol: "mqtt",
                status: "degraded",
                endpoint: "mqtts://broker.local:8883",
                station_id: null,
                node_mappings_json: {},
                handshake_json: {},
                timeout_settings_json: {},
                capability_json: { protocol: "mqtt", reported_by: "runtime_connector", connected: true },
                last_error: null,
                last_tested_at: null,
                last_heartbeat_at: null,
                last_report_at: "2026-01-01T00:00:00Z",
                created_by_id: "user",
                created_at: "",
                updated_at: "",
            },
        ]);
        const deliveries = vi.spyOn(crystalApi, "listIndustrialDeliveries");
        mount(<CrystalIndustrialIntegrationsPage />);

        expect(await screen.findByText("Report stale")).toBeInTheDocument();
        expect(screen.getByText(/current connectivity is unknown/)).toBeInTheDocument();
        expect(screen.getByText(/Last reported capability: connected/)).toBeInTheDocument();
        expect(deliveries).not.toHaveBeenCalled();
    });

    it("paginates loaded collections without hiding remaining records", async () => {
        const items = Array.from({ length: 11 }, (_, i) => ({ id: String(i), name: `Station ${i}` }));
        mount(<ResourceList items={items} render={(item) => item.name} />);
        expect(screen.getByText("Station 0")).toBeInTheDocument();
        expect(screen.queryByText("Station 10")).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole("button", { name: "Next page" }));
        expect(screen.getByText("Station 10")).toBeInTheDocument();
        await waitFor(() => expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled());
    });
});
