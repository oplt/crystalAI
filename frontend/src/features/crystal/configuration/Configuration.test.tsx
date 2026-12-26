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

beforeEach(() => vi.restoreAllMocks());

describe("configuration mutations", () => {
    it("requires a production run with a dataset image", async () => {
        vi.spyOn(crystalApi, "listDatasetItems").mockResolvedValue([]);
        mount(<DatasetImages datasetId="dataset" />);
        expect(await screen.findByLabelText("Production run")).toBeRequired();
        expect(screen.getByText(/same run identifier/)).toBeInTheDocument();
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
        await userEvent.type(await screen.findByLabelText("Name"), "Line A");
        await userEvent.type(screen.getByLabelText("Location"), "Factory");
        await userEvent.click(screen.getByRole("button", { name: "Create station" }));
        await screen.findByText("Line A — active");
        expect(save).toHaveBeenCalledWith({ name: "Line A", description: "", location: "Factory" }, expect.anything());
        expect(client.getQueryData(queryKeys.crystal.stations())).toEqual([station]);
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
        vi.spyOn(crystalApi, "listTrainingJobs").mockResolvedValue([
            {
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
            },
        ]);
        const cancel = vi.spyOn(crystalApi, "cancelTrainingJob").mockResolvedValue({} as never);
        mount(<CrystalTrainingPage />);
        expect(await screen.findByText("Nightly detector")).toBeInTheDocument();
        expect(screen.getByText("Not production eligible")).toBeInTheDocument();
        await userEvent.click(screen.getByRole("button", { name: "Cancel job" }));
        await waitFor(() => expect(cancel).toHaveBeenCalledWith("job-1"));
    });

    it("distinguishes CONFIG_VALID, connected, and acknowledged PLC states without offering PLC tests", async () => {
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
                status: "acknowledged",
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
        const testConnection = vi.spyOn(crystalApi, "testIndustrialIntegration");
        mount(<CrystalIndustrialIntegrationsPage />);
        expect(await screen.findByText("Connected (unacknowledged)")).toBeInTheDocument();
        expect(screen.getByText("CONFIG_VALID")).toBeInTheDocument();
        expect(screen.getByText("Application acknowledged")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Connect PLC" })).toBeDisabled();
        expect(screen.queryByRole("button", { name: /Test webhook/ })).not.toBeInTheDocument();
        expect(testConnection).not.toHaveBeenCalled();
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
