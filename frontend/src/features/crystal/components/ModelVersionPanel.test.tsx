import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { crystalApi, type CrystalModelDetail, type CrystalModelVersion } from "@/api/crystal";
import { ModelVersionPanel } from "./ModelVersionPanel";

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
                <ModelVersionPanel model={model} onChanged={onChanged} />
            </QueryClientProvider>,
        );
        fireEvent.click(screen.getByRole("button", { name: "Validate" }));
        await waitFor(() => expect(validate).toHaveBeenLastCalledWith("version"));
        await waitFor(() => expect(onChanged).toHaveBeenCalledOnce());
    },
);
