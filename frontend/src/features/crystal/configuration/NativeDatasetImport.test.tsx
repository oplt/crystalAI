import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { NativeDatasetImport } from "./NativeDatasetImport";

vi.mock("@/api/crystal", () => ({ crystalApi: { importNativeDataset: vi.fn() } }));

it("submits the selected native archive and surfaces import failure", async () => {
    vi.mocked(crystalApi.importNativeDataset).mockRejectedValue(new Error("Invalid native archive"));
    render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
            <NativeDatasetImport datasetId="dataset" />
        </QueryClientProvider>,
    );
    const file = new File(["archive"], "dataset.zip", { type: "application/zip" });
    fireEvent.change(screen.getByLabelText("Imported version"), { target: { value: "native-v1" } });
    fireEvent.change(screen.getByLabelText("Dataset ZIP archive"), { target: { files: [file] } });
    fireEvent.submit(screen.getByRole("form", { name: "Import dataset version" }));
    await waitFor(() =>
        expect(crystalApi.importNativeDataset).toHaveBeenCalledWith("dataset", {
            file,
            source_format: "mvtec",
            version: "native-v1",
            license_metadata: "{}",
        }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid native archive");
});

it.each(["visa", "mot", "coco", "yolo", "classification", "segmentation"])(
    "submits a %s archive with its selected format",
    async (format) => {
        vi.mocked(crystalApi.importNativeDataset).mockRejectedValue(new Error("Import fixture"));
        render(
            <QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
                <NativeDatasetImport datasetId="dataset" />
            </QueryClientProvider>,
        );
        fireEvent.change(screen.getByLabelText("Source format"), { target: { value: format } });
        fireEvent.change(screen.getByLabelText("Imported version"), { target: { value: "supervised-v1" } });
        const file = new File(["archive"], "dataset.zip", { type: "application/zip" });
        fireEvent.change(screen.getByLabelText("Dataset ZIP archive"), { target: { files: [file] } });
        fireEvent.submit(screen.getByRole("form", { name: "Import dataset version" }));
        await waitFor(() =>
            expect(crystalApi.importNativeDataset).toHaveBeenLastCalledWith("dataset", {
                file,
                source_format: format,
                version: "supervised-v1",
                license_metadata: "{}",
            }),
        );
    },
);
