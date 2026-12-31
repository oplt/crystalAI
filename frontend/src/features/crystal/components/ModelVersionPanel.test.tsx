import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { crystalApi, type CrystalModelDetail, type CrystalModelVersion } from "@/api/crystal";
import { ModelVersionPanel } from "./ModelVersionPanel";

afterEach(() => vi.restoreAllMocks());

const version: CrystalModelVersion = {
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

it.each(["object_detection", "anomaly", "classification", "segmentation"])(
    "validates %s versions and refreshes the model",
    async (task) => {
        const validate = vi
            .spyOn(crystalApi, "validateModelVersion")
            .mockResolvedValue({ ...version, status: "ready" });
        const onChanged = vi.fn().mockResolvedValue(undefined);
        const model: CrystalModelDetail = {
            id: "model",
            name: "Model",
            task_type: task,
            description: null,
            created_by_id: "user",
            created_at: version.created_at,
            updated_at: version.updated_at,
            versions: [version],
        };
        render(
            <QueryClientProvider client={new QueryClient()}>
                <ModelVersionPanel
                    model={model}
                    onChanged={onChanged}
                    uploadOpen={false}
                    onUploadOpenChange={vi.fn()}
                />
            </QueryClientProvider>,
        );
        fireEvent.click(screen.getByRole("button", { name: "Validate" }));
        await waitFor(() => expect(validate).toHaveBeenLastCalledWith("version"));
        await waitFor(() => expect(onChanged).toHaveBeenCalledOnce());
    },
);

it.each([
    ["object_detection", "weights.pt", "pt"],
    ["object_detection", "model.onnx", "onnx"],
    ["anomaly", "anomaly.onnx", "onnx"],
    ["segmentation", "mask.onnx", "onnx"],
    ["classification", "classifier.onnx", "onnx"],
    ["classification", "classifier.pt", "pt"],
])("uploads %s artifact %s with the matching format", async (task, filename, format) => {
    const upload = vi.spyOn(crystalApi, "uploadModelVersion").mockResolvedValue({
        ...version,
        status: format === "pt" ? "converting" : "uploaded",
    });
    const onChanged = vi.fn().mockResolvedValue(undefined);
    const model: CrystalModelDetail = {
        id: "model",
        name: "Model",
        task_type: task,
        description: null,
        created_by_id: "user",
        created_at: version.created_at,
        updated_at: version.updated_at,
        versions: [],
    };
    render(
        <QueryClientProvider client={new QueryClient()}>
            <ModelVersionPanel model={model} onChanged={onChanged} uploadOpen={false} onUploadOpenChange={vi.fn()} />
        </QueryClientProvider>,
    );

    const fileLabel =
        task === "object_detection" || task === "classification"
            ? "ONNX or YOLO checkpoint (.pt)"
            : "ONNX model (.onnx)";
    fireEvent.change(screen.getByLabelText(fileLabel), {
        target: { files: [new File(["checkpoint"], filename)] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload version" }));

    await waitFor(() => expect(upload).toHaveBeenCalledOnce());
    const formData = upload.mock.calls[0][1];
    expect(formData.get("format")).toBe(format);
    await waitFor(() => expect(onChanged).toHaveBeenCalledOnce());
});

it.each(["anomaly", "segmentation"])("rejects YOLO checkpoints for %s models", (task) => {
    const upload = vi.spyOn(crystalApi, "uploadModelVersion");
    const model: CrystalModelDetail = {
        id: "model",
        name: "Model",
        task_type: task,
        description: null,
        created_by_id: "user",
        created_at: version.created_at,
        updated_at: version.updated_at,
        versions: [],
    };
    render(
        <QueryClientProvider client={new QueryClient()}>
            <ModelVersionPanel model={model} onChanged={vi.fn()} uploadOpen onUploadOpenChange={vi.fn()} />
        </QueryClientProvider>,
    );

    fireEvent.change(screen.getByLabelText("ONNX model (.onnx)"), {
        target: { files: [new File(["checkpoint"], "checkpoint.pt")] },
    });

    expect(screen.getByRole("alert")).toHaveTextContent("unsupported file type");
    expect(screen.getByRole("button", { name: "Upload version" })).toBeDisabled();
    expect(upload).not.toHaveBeenCalled();
});

it("shows the controlled upload form without repeating the model header", () => {
    const model: CrystalModelDetail = {
        id: "model",
        name: "Model",
        task_type: "object_detection",
        description: "Detects defects",
        created_by_id: "user",
        created_at: version.created_at,
        updated_at: version.updated_at,
        versions: [version],
    };
    const onUploadOpenChange = vi.fn();
    const { rerender } = render(
        <QueryClientProvider client={new QueryClient()}>
            <ModelVersionPanel
                model={model}
                onChanged={vi.fn()}
                uploadOpen={false}
                onUploadOpenChange={onUploadOpenChange}
            />
        </QueryClientProvider>,
    );

    expect(screen.queryByText("Model")).not.toBeInTheDocument();
    expect(screen.queryByText("Detects defects")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete Model" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("ONNX or YOLO checkpoint (.pt)")).not.toBeInTheDocument();

    rerender(
        <QueryClientProvider client={new QueryClient()}>
            <ModelVersionPanel model={model} onChanged={vi.fn()} uploadOpen onUploadOpenChange={onUploadOpenChange} />
        </QueryClientProvider>,
    );

    expect(screen.getByLabelText("ONNX or YOLO checkpoint (.pt)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onUploadOpenChange).toHaveBeenCalledWith(false);
});

it("deletes a version after confirmation and refreshes the model", async () => {
    const remove = vi.spyOn(crystalApi, "deleteModelVersion").mockResolvedValue(undefined);
    const onChanged = vi.fn().mockResolvedValue(undefined);
    const model: CrystalModelDetail = {
        id: "model",
        name: "Model",
        task_type: "object_detection",
        description: null,
        created_by_id: "user",
        created_at: version.created_at,
        updated_at: version.updated_at,
        versions: [version],
    };
    render(
        <QueryClientProvider client={new QueryClient()}>
            <ModelVersionPanel model={model} onChanged={onChanged} uploadOpen={false} onUploadOpenChange={vi.fn()} />
        </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Delete version 1.0.0" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete" }));

    await waitFor(() => expect(remove).toHaveBeenCalledWith("version"));
    await waitFor(() => expect(onChanged).toHaveBeenCalledOnce());
});
