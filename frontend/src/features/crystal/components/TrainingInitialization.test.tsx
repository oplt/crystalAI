import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { TrainingJobForm } from "./TrainingJobForm";

vi.mock("../hooks/useTrainingDataset", () => ({
    useTrainingDataset: () => ({
        version: { id: "dataset-version", manifest_json: { task_type: "detection" } },
        datasets: { isError: false },
        versions: { isError: false },
    }),
}));
vi.mock("./TrainingDatasetPicker", () => ({
    TrainingDatasetPicker: () => <input name="dataset_version_id" value="dataset-version" readOnly />,
}));

const checkpoint = {
    model_id: "model",
    model_name: "Inspected YOLO26",
    model_task_type: "object_detection",
    version_id: "checkpoint-version",
    version: "v1",
    base_model: "yolo26n.pt" as const,
    checkpoint_checksum: "a".repeat(64),
    checkpoint_format: "ultralytics.pt",
    task_compatible: true,
};

function mount() {
    render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
            <TrainingJobForm
                trainingModule={{
                    key: "training",
                    available: true,
                    providers: {
                        local: {
                            enabled: true,
                            ready: true,
                            reason: "Ready",
                            supported_tasks: ["object_detection"],
                            base_models: ["yolo11n.pt"],
                            devices: ["cpu"],
                        },
                    },
                }}
            />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(crystalApi, "listEligibleCheckpoints").mockResolvedValue({ items: [checkpoint] });
    vi.spyOn(crystalApi, "createTrainingJob").mockRejectedValue(new Error("Submission fixture"));
});

it("submits the selected checkpoint architecture and fine-tuning preset", async () => {
    mount();
    fireEvent.change(screen.getByLabelText("Initialization mode"), { target: { value: "finetune" } });
    await screen.findByRole("option", { name: "Inspected YOLO26 · v1" });
    fireEvent.change(screen.getByLabelText("Source checkpoint"), { target: { value: checkpoint.version_id } });
    fireEvent.change(screen.getByLabelText("Job name"), { target: { value: "Fine tune" } });
    fireEvent.submit(screen.getByRole("form", { name: "Start training" }));
    await waitFor(() =>
        expect(crystalApi.createTrainingJob).toHaveBeenCalledWith(
            expect.objectContaining({
                init_mode: "finetune",
                source_model_version_id: checkpoint.version_id,
                base_model: "yolo26n.pt",
                learning_rate: 0.0001,
                epochs: 20,
            }),
        ),
    );
    expect(screen.queryByRole("option", { name: "Resume interrupted training" })).not.toBeInTheDocument();
});

it("blocks fine-tuning when checkpoint retrieval fails", async () => {
    vi.mocked(crystalApi.listEligibleCheckpoints).mockRejectedValue(new Error("Unavailable"));
    mount();
    fireEvent.change(screen.getByLabelText("Initialization mode"), { target: { value: "finetune" } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load compatible checkpoints.");
    expect(screen.getByRole("button", { name: "Start training" })).toBeDisabled();
    expect(crystalApi.createTrainingJob).not.toHaveBeenCalled();
});
