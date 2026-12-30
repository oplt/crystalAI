import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { crystalApi, type CrystalDataset, type CrystalDatasetVersion } from "@/api/crystal";
import CrystalDatasetsPage from "./CrystalDatasetsPage";

const dataset: CrystalDataset = {
    id: "bottle",
    name: "bottle",
    description: "Bottle inspection",
    created_by_id: "user",
    created_at: "2026-12-29T00:00:00Z",
    updated_at: "2026-12-29T00:00:00Z",
};
const version: CrystalDatasetVersion = {
    id: "version-1",
    dataset_id: "bottle",
    version: "bottle-v1",
    status: "published",
    train_count: 176,
    validation_count: 33,
    test_count: 83,
    checksum: "a".repeat(64),
    manifest_json: {
        task_type: "anomaly",
        classes: [
            { id: 0, name: "good" },
            { id: 1, name: "broken" },
        ],
    },
    validation_error: null,
    created_by_id: "user",
    created_at: "2026-12-29T00:00:00Z",
    published_at: "2026-12-29T00:00:00Z",
    published_by_id: "user",
};

function mount(path = "/crystal/datasets") {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[path]}>
                <CrystalDatasetsPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(crystalApi, "overview").mockResolvedValue({ role: "editor", modules: [] });
    vi.spyOn(crystalApi, "listDatasets").mockResolvedValue([dataset]);
    vi.spyOn(crystalApi, "listDatasetVersions").mockResolvedValue([version]);
    vi.spyOn(crystalApi, "listDatasetClasses").mockResolvedValue([]);
    vi.spyOn(crystalApi, "listDatasetItems").mockResolvedValue([]);
    vi.spyOn(crystalApi, "deleteDataset").mockResolvedValue(undefined);
});

it("shows a catalog with confirmed snapshot counts and no inline forms", async () => {
    mount();
    const table = await screen.findByRole("table", { name: "Dataset catalog" });
    expect(await within(table).findByText("292")).toBeInTheDocument();
    expect(within(table).getByText("2")).toBeInTheDocument();
    expect(within(table).getByText("Published")).toBeInTheDocument();
    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Previous page" })).not.toBeInTheDocument();
    expect(crystalApi.listDatasetItems).not.toHaveBeenCalled();
    expect(crystalApi.listDatasetClasses).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Open bottle" }));
    expect(await screen.findByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Training: 176")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "View version" }));
    expect(await screen.findByRole("tab", { name: "Versions" })).toHaveAttribute("aria-selected", "true");
});

it("opens dataset creation in a dialog and navigates to its overview", async () => {
    const create = vi.spyOn(crystalApi, "createDataset").mockResolvedValue(dataset);
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "New dataset" }));
    const dialog = screen.getByRole("dialog", { name: "New dataset" });
    await userEvent.type(within(dialog).getByLabelText("Name"), "bottle");
    fireEvent.submit(within(dialog).getByRole("form", { name: "Create dataset" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith({ name: "bottle", description: "" }));
    expect(await screen.findByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("uses unknown counts when a dataset has no snapshot", async () => {
    vi.mocked(crystalApi.listDatasetVersions).mockResolvedValue([]);
    mount();
    const table = await screen.findByRole("table", { name: "Dataset catalog" });
    expect(await within(table).findByText("No versions")).toBeInTheDocument();
    expect(within(table).queryByText("0")).not.toBeInTheDocument();
    const cells = within(table).getAllByRole("cell");
    expect(cells[1]).toHaveTextContent("—");
    expect(cells[2]).toHaveTextContent("—");
});

it("keeps upload behind a dialog and labels editable content separately from snapshots", async () => {
    mount("/crystal/datasets?dataset=bottle&tab=images");
    expect(await screen.findByRole("tab", { name: "Images" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByLabelText("Production run")).not.toBeInTheDocument();
    expect(await screen.findByText(/imported.*version/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Upload image" }));
    expect(screen.getByLabelText("Production run")).toBeRequired();
    expect(screen.getByText(/uploaded without annotations/)).toBeInTheDocument();
});

it("validates version percentages immediately and sends backend ratios", async () => {
    const create = vi.spyOn(crystalApi, "createDatasetVersion").mockResolvedValue({ ...version, status: "draft" });
    mount("/crystal/datasets?dataset=bottle&tab=versions");
    await userEvent.click(await screen.findByRole("button", { name: "Create version" }));
    const dialog = screen.getByRole("dialog", { name: "Create version" });
    fireEvent.change(within(dialog).getByLabelText("Training (%)"), { target: { value: "80" } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent("100%");
    expect(within(dialog).getByRole("button", { name: "Create dataset version" })).toBeDisabled();
    expect(within(dialog).getByLabelText("Training (%)")).not.toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Training (%)"), { target: { value: "70" } });
    await userEvent.type(within(dialog).getByLabelText("Dataset version"), "bottle-v2");
    fireEvent.submit(within(dialog).getByRole("form", { name: "Create dataset version" }));
    await waitFor(() =>
        expect(create).toHaveBeenCalledWith("bottle", {
            version: "bottle-v2",
            train_ratio: 0.7,
            validation_ratio: 0.15,
            test_ratio: 0.15,
            split_policy: "group_hash",
        }),
    );
});

it("hides mutation actions for viewers", async () => {
    vi.mocked(crystalApi.overview).mockResolvedValue({ role: "viewer", modules: [] });
    mount("/crystal/datasets?dataset=bottle&tab=versions");
    await screen.findByRole("tab", { name: "Versions" });
    expect(screen.queryByRole("button", { name: "Create version" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Import native dataset" })).not.toBeInTheDocument();
});

it("hides dataset deletion in the catalog for viewers", async () => {
    vi.mocked(crystalApi.overview).mockResolvedValue({ role: "viewer", modules: [] });
    mount();
    await screen.findByRole("table", { name: "Dataset catalog" });
    expect(screen.queryByRole("button", { name: "Delete bottle" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New dataset" })).not.toBeInTheDocument();
});

it("confirms dataset deletion from the catalog and refreshes it", async () => {
    const remove = vi.mocked(crystalApi.deleteDataset);
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "Delete bottle" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete dataset?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(remove).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Delete bottle" }));
    const confirmDialog = screen.getByRole("alertdialog", { name: "Delete dataset?" });
    await userEvent.click(within(confirmDialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("bottle"));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() => expect(crystalApi.listDatasets).toHaveBeenCalledTimes(2));
});

it("disables deletion while the request is pending", async () => {
    let resolveDelete!: () => void;
    const pendingDelete = new Promise<void>((resolve) => {
        resolveDelete = resolve;
    });
    vi.mocked(crystalApi.deleteDataset).mockReturnValue(pendingDelete);
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "Delete bottle" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete dataset?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Deleting…" })).toBeDisabled());
    resolveDelete();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
});

it("keeps the delete dialog open and shows the failure", async () => {
    vi.mocked(crystalApi.deleteDataset).mockRejectedValue(
        new Error("Dataset is referenced by training jobs and cannot be deleted."),
    );
    mount();
    await userEvent.click(await screen.findByRole("button", { name: "Delete bottle" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete dataset?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
        "Dataset is referenced by training jobs and cannot be deleted.",
    );
    expect(screen.getByRole("alertdialog", { name: "Delete dataset?" })).toBeInTheDocument();
});

it("browses imported snapshot images and classes when editable records are empty", async () => {
    vi.mocked(crystalApi.listDatasetVersions).mockResolvedValue([
        {
            ...version,
            manifest_json: {
                ...version.manifest_json,
                items: [
                    {
                        filename: "bottle.png",
                        storage_key: "managed/bottle.png",
                        sequence_key: "bottle-run",
                        split: "test",
                        annotations: [{ is_anomaly: true }],
                    },
                ],
            },
        },
    ]);
    mount("/crystal/datasets?dataset=bottle&tab=images");
    expect(await screen.findByText("bottle.png")).toBeInTheDocument();
    expect(screen.getByText("bottle-run")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Classes" }));
    expect(await screen.findByText("broken")).toBeInTheDocument();
    expect(screen.getByText("good")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Class source"), "working");
    expect(screen.getByText(/No classes yet/)).toBeInTheDocument();
});

it("preserves source assignments without requiring split percentages", async () => {
    const create = vi.spyOn(crystalApi, "createDatasetVersion").mockResolvedValue({ ...version, status: "validated" });
    mount("/crystal/datasets?dataset=bottle&tab=versions");
    await userEvent.click(await screen.findByRole("button", { name: "Create version" }));
    const dialog = screen.getByRole("dialog", { name: "Create version" });
    await userEvent.selectOptions(within(dialog).getByLabelText("Split policy"), "preserve_source");
    expect(within(dialog).queryByLabelText("Training (%)")).not.toBeInTheDocument();
    expect(within(dialog).getByText(/Images keep their assigned split/)).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Dataset version"), "bottle-v2");
    fireEvent.submit(within(dialog).getByRole("form", { name: "Create dataset version" }));
    await waitFor(() =>
        expect(create).toHaveBeenCalledWith("bottle", {
            version: "bottle-v2",
            split_policy: "preserve_source",
            train_ratio: 0.7,
            validation_ratio: 0.15,
            test_ratio: 0.15,
        }),
    );
});

it("publishes a validated version from its own workspace", async () => {
    vi.mocked(crystalApi.listDatasetVersions).mockResolvedValue([{ ...version, status: "validated" }]);
    const publish = vi.spyOn(crystalApi, "publishDatasetVersion").mockResolvedValue(version);
    mount("/crystal/datasets?dataset=bottle&tab=versions");
    await userEvent.click(await screen.findByRole("button", { name: "Publish dataset bottle-v1" }));
    await waitFor(() => expect(publish).toHaveBeenCalledWith(version.id));
});

it("filters a larger catalog and only loads summaries for visible rows", async () => {
    vi.mocked(crystalApi.listDatasets).mockResolvedValue(
        Array.from({ length: 12 }, (_, i) => ({ ...dataset, id: `dataset-${i}`, name: `Dataset ${i}` })),
    );
    mount();
    await screen.findByRole("table", { name: "Dataset catalog" });
    expect(crystalApi.listDatasetVersions).toHaveBeenCalledTimes(10);
    await userEvent.type(screen.getByRole("searchbox", { name: "Search datasets" }), "Dataset 11");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("1 result"));
    expect(screen.getByRole("button", { name: "Open Dataset 11" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next page" })).not.toBeInTheDocument();
});
