import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import CrystalModelsPage from "./CrystalModelsPage";

vi.mock("../hooks/useCrystalModels", () => {
    const model = {
        id: "model",
        name: "Detector",
        task_type: "object_detection",
        description: "Detects defects",
        created_by_id: "user",
        created_at: "2026-12-30T00:00:00Z",
        updated_at: "2026-12-30T00:00:00Z",
    };
    const version = {
        id: "version",
        model_id: "model",
        version: "1.0.0",
        format: "onnx",
        storage_key: "artifact",
        checksum: "a".repeat(64),
        metadata_json: {},
        provenance_json: {},
        status: "uploaded",
        validation_error: null,
        created_by_id: "user",
        approved_by_id: null,
        approved_at: null,
        created_at: "2026-12-30T00:00:00Z",
        updated_at: "2026-12-30T00:00:00Z",
    };
    return {
        useCrystalModels: () => ({
            models: [model],
            details: [{ ...model, versions: [version] }],
            isLoading: false,
            isError: false,
            error: null,
            refetch: vi.fn(),
        }),
    };
});

function renderPage() {
    render(
        <QueryClientProvider client={new QueryClient()}>
            <CrystalModelsPage />
        </QueryClientProvider>,
    );
}

it("renders the model list columns and expands a row to show versions", () => {
    renderPage();

    expect(screen.getByRole("columnheader", { name: "Name" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Task type" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Description" })).toBeInTheDocument();
    expect(screen.getByText("Detector")).toBeInTheDocument();
    expect(screen.getByText("Object detection")).toBeInTheDocument();
    expect(screen.getByText("Detects defects")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload new version for Detector" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete Detector" })).toBeInTheDocument();
    expect(screen.queryByText("Version 1.0.0")).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("Detector").closest("tr")!);

    expect(screen.getByText("Version 1.0.0")).toBeInTheDocument();
    expect(screen.queryByLabelText("ONNX or YOLO checkpoint (.pt)")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload new version for Detector" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete Detector" })).toBeInTheDocument();
    expect(screen.getAllByText("Detector")).toHaveLength(1);
});

it("opens the row and upload form from the model row upload button", () => {
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Upload new version for Detector" }));

    expect(screen.getByText("Version 1.0.0")).toBeInTheDocument();
    expect(screen.getByLabelText("ONNX or YOLO checkpoint (.pt)")).toBeInTheDocument();
});
