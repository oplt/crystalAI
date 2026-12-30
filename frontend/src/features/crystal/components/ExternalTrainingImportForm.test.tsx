import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { crystalApi, type CrystalTrainingJob } from "@/api/crystal";
import { ExternalTrainingImportForm } from "./ExternalTrainingImportForm";

function jobFor(task: string): CrystalTrainingJob {
    return {
        id: "job",
        name: "Task training",
        provider: "colab",
        status: "waiting_import",
        dataset_version_id: "dataset",
        dataset_checksum: "a".repeat(64),
        dataset_snapshot_json: { task_type: task, items: [{ split: "train" }, { split: "test" }, { split: "test" }] },
        model_id: null,
        model_version_id: null,
        config_json: {},
        metrics_json: {},
        evaluation_json: {},
        logs_json: [],
        portable_export_json: {},
        export_storage_key: null,
        export_checksum: null,
        progress: 0,
        current_epoch: 0,
        total_epochs: 1,
        error_message: null,
        cancel_requested: false,
        created_by_id: "user",
        created_at: "2026-12-30T00:00:00Z",
        started_at: null,
        completed_at: null,
    };
}

it.each(["classification", "semantic_segmentation"])("imports %s metrics and model signature", async (task) => {
    const importModel = vi.spyOn(crystalApi, "importTrainingJob").mockRejectedValue(new Error("Import fixture"));
    const job = jobFor(task);
    render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
            <ExternalTrainingImportForm job={job} />
        </QueryClientProvider>,
    );
    const file = new File(["onnx"], "model.onnx");
    fireEvent.change(screen.getByLabelText("ONNX model artifact"), { target: { files: [file] } });
    const labels = task === "classification" ? ["Accuracy", "Macro F1"] : ["Precision", "Recall", "F1", "IoU"];
    for (const label of labels) fireEvent.change(screen.getByLabelText(label), { target: { value: "0.9" } });
    const metadata = {
        task: task === "classification" ? "classification" : "segmentation",
        signature: {
            input_name: "image",
            output_name: "output",
            input_shape: [1, 3, 32, 32],
            ...(task === "classification"
                ? { output_shape: [1, 2], num_classes: 2 }
                : { output_shape: [1, 1, 32, 32], mask_layout: "NCHW" }),
        },
    };
    fireEvent.change(screen.getByLabelText("Model metadata JSON"), { target: { value: JSON.stringify(metadata) } });
    fireEvent.submit(screen.getByRole("form", { name: "Import model for Task training" }));
    const evaluation =
        task === "classification"
            ? { accuracy: 0.9, macro_f1: 0.9, sample_count: 2 }
            : { precision: 0.9, recall: 0.9, f1: 0.9, iou: 0.9 };
    await waitFor(() =>
        expect(importModel).toHaveBeenLastCalledWith(
            expect.objectContaining({
                jobId: job.id,
                file,
                metadata,
                evaluation,
                datasetChecksum: job.dataset_checksum,
            }),
        ),
    );
    expect(screen.queryByLabelText("mAP50")).not.toBeInTheDocument();
});
