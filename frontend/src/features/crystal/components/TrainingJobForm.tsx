import { useId, useState } from "react";
import { z } from "zod";
import { crystalApi, type CrystalModule, type CrystalTrainingJob } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, TextField } from "../configuration/OperationForm";
import { useTrainingDataset } from "../hooks/useTrainingDataset";
import { TrainingDatasetPicker } from "./TrainingDatasetPicker";
import { TrainingParameters } from "./TrainingParameters";
import { readyTrainingProviders, trainingChoices } from "./trainingUtils";

const createJobSchema = z.object({
    name: z.string().trim().min(1, "Job name is required.").max(128),
    dataset_version_id: z.string().min(1, "Choose a published dataset version."),
    provider: z.enum(["external", "local"]),
    epochs: z.coerce.number().int().min(1).max(1000).default(10),
    batch_size: z.coerce.number().int().min(1).max(1024).default(16),
    image_size: z.coerce.number().int().min(32).max(4096),
    learning_rate: z.coerce.number().gt(0).max(1).default(0.001),
    seed: z.coerce
        .number()
        .int()
        .min(0)
        .max(2 ** 31 - 1)
        .default(42),
    base_model: z.string().min(1, "Choose a training base model."),
    device: z.string().min(1, "Choose a device."),
    idempotency_key: z.string().min(1).max(128),
});
function activeProvider(selected: string, providers: { id: string }[]) {
    return providers.some((item) => item.id === selected) ? selected : (providers[0]?.id ?? "external");
}

export function TrainingJobForm({
    trainingModule,
    onSuccess,
}: {
    trainingModule: CrystalModule | undefined;
    onSuccess?: (job: CrystalTrainingJob) => void;
}) {
    const selection = useTrainingDataset();
    const helpId = useId();
    const [selectedProvider, setProvider] = useState("external");
    const [selectedBase, setBase] = useState("");
    const [requestKey, setRequestKey] = useState(() => crypto.randomUUID());
    const providers = readyTrainingProviders(trainingModule);
    const provider = activeProvider(selectedProvider, providers);
    const choices = trainingChoices(trainingModule, provider, selection.version, selectedBase);
    const blocked = [
        !selection.version,
        !choices.ready,
        !choices.base,
        !choices.devices.length,
        selection.datasets.isError,
        selection.versions.isError,
    ].some(Boolean);
    return (
        <OperationForm
            schema={createJobSchema}
            mutationFn={(payload) => crystalApi.createTrainingJob(payload)}
            invalidate={[queryKeys.crystal.training]}
            label={provider === "external" ? "Create training package" : "Start training"}
            submitDisabled={blocked}
            onSuccess={(job) => {
                setRequestKey(crypto.randomUUID());
                onSuccess?.(job);
            }}
        >
            <TextField name="name" label="Job name" required maxLength={128} />
            <TrainingDatasetPicker selection={selection} />
            <RecordSelect
                name="provider"
                label="Provider"
                aria-describedby={`${helpId}-provider`}
                options={providers}
                placeholder={providers.length ? null : "No providers available"}
                disabled={!providers.length}
                value={provider}
                onChange={(event) => {
                    setProvider(event.target.value);
                    setBase("");
                }}
            />
            <p id={`${helpId}-provider`} className="text-sm text-muted-foreground">
                {provider === "external"
                    ? "Train in your own environment using a downloadable package."
                    : "Train automatically on a connected local worker."}
            </p>
            {!choices.ready ? (
                <p className="text-sm text-muted-foreground">
                    No ready provider supports this dataset task. Check provider availability before creating a job.
                </p>
            ) : null}
            <RecordSelect
                name="base_model"
                label="Base model"
                aria-describedby={`${helpId}-base`}
                options={choices.bases.map((name) => ({
                    id: name,
                    name: {
                        crystal_conv_autoencoder: "Crystal anomaly autoencoder",
                        efficientad: "EfficientAD",
                        patchcore: "PatchCore",
                    }[name] ?? name,
                }))}
                placeholder={choices.bases.length ? null : "No compatible base models"}
                disabled={!choices.bases.length}
                value={choices.base}
                onChange={(event) => setBase(event.target.value)}
            />
            <p id={`${helpId}-base`} className="text-sm text-muted-foreground">
                {choices.anomaly
                    ? "The starting model learns from normal training images and calibrates on normal validation images. The test split stays held out."
                    : "The starting checkpoint for training a detector. Uploaded ONNX files are for inference; training needs a trainable YOLO checkpoint."}
            </p>
            {choices.anomaly ? (
                <input type="hidden" name="device" value="cpu" />
            ) : (
                <RecordSelect
                    key={`${provider}-${choices.anomaly}`}
                    name="device"
                    label="Device"
                    options={choices.devices.map((device) => ({ id: device, name: device === "cpu" ? "CPU" : device }))}
                    defaultValue={choices.devices[0]}
                />
            )}
            <TrainingParameters key={choices.base} anomaly={choices.anomaly} baseModel={choices.base} />
            <input type="hidden" name="idempotency_key" value={requestKey} />
            <div className="space-y-2 rounded-sm border border-border p-4 text-sm" aria-label="Training review">
                <p className="font-medium">What happens next</p>
                {provider === "external" ? (
                    <p>
                        Creates a downloadable package for this published snapshot. Run the package in your own training
                        environment, then import the ONNX model and held-out evaluation
                        {choices.anomaly ? " with calibration metadata" : ""}. The selected device applies to that
                        external environment.
                    </p>
                ) : (
                    <p>
                        The isolated worker will queue this snapshot for training on the selected device. Track progress
                        here and review the registered model when training completes.
                    </p>
                )}
            </div>
        </OperationForm>
    );
}
