import { useId, useState } from "react";
import { z } from "zod";
import { crystalApi, type CrystalModule, type CrystalTrainingJob } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, TextField } from "../configuration/OperationForm";
import { useTrainingDataset } from "../hooks/useTrainingDataset";
import { TrainingDatasetPicker } from "./TrainingDatasetPicker";
import { TrainingParameters } from "./TrainingParameters";
import { allTrainingProviders, trainingChoices, trainingProviderLabel } from "./trainingUtils";

const createJobSchema = z.object({
    name: z.string().trim().min(1, "Job name is required.").max(128),
    dataset_version_id: z.string().min(1, "Choose a published dataset version."),
    provider: z.enum(["external", "local", "kaggle", "colab"]),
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
function activeProvider(selected: string, providers: { id: string }[], module: CrystalModule | undefined) {
    const available = (id: string) => Boolean(module?.providers?.[id]?.enabled);
    if (providers.some((item) => item.id === selected) && (!module || available(selected))) return selected;
    return providers.find((item) => available(item.id))?.id ?? providers[0]?.id ?? "external";
}

type TrainingChoices = ReturnType<typeof trainingChoices>;

function actionLabel(provider: string) {
    const labels: Record<string, string> = {
        local: "Start training",
        kaggle: "Submit to Kaggle",
        colab: "Create Colab notebook",
    };
    return labels[provider] ?? "Create training package";
}

function providerHelp(provider: string) {
    const descriptions: Record<string, string> = {
        local: "Train automatically on a connected local worker.",
        kaggle: "Submit a private Kaggle CPU kernel. Import the trained model and evaluation back here.",
        colab: "Generate a Google Colab CPU notebook. Run it and import the trained model back here.",
    };
    return descriptions[provider] ?? "Train in your own environment using a downloadable package.";
}

function providerIssue(
    capability: NonNullable<CrystalModule["providers"]>[string] | undefined,
    provider: string,
    task: string,
) {
    if (capability?.enabled && !capability.ready) return capability.reason;
    return `${trainingProviderLabel(provider)} does not support ${task.replaceAll("_", " ")} training.`;
}

function BaseModelHelp({ choices }: { choices: TrainingChoices }) {
    const descriptions: Record<string, string> = {
        anomaly:
            "The starting model learns from normal training images and calibrates on normal validation images. The test split stays held out.",
        classification:
            "A compact classifier learns one image class per sample and is measured only on the held out test split.",
        semantic_segmentation:
            "A compact binary mask model learns background and defect pixels; test masks are reserved for final evaluation.",
    };
    return (
        <p className="text-sm text-muted-foreground" id="training-base-help">
            {descriptions[choices.task] ??
                "The starting checkpoint for training a detector. Uploaded ONNX files are for inference; training needs a trainable YOLO checkpoint."}
        </p>
    );
}

function TrainingReview({ provider, anomaly }: { provider: string; anomaly: boolean }) {
    const review: Record<string, string> = {
        local: "The isolated worker will queue this snapshot for training on the selected device. Track progress here and review the registered model when training completes.",
        kaggle:
            "A private Kaggle dataset and CPU kernel will be created from this snapshot. After the remote training finishes, import the ONNX model and held-out evaluation here to register the result.",
        colab:
            "A Google Colab notebook with CPU execution will be generated for this snapshot. Download and run it, then import the ONNX model and held-out evaluation here to register the result.",
    };
    const external = `Creates a downloadable package for this published snapshot. Run it in your own training environment, then import the ONNX model and held-out evaluation${anomaly ? " with calibration metadata" : ""}. The selected device applies to that environment.`;
    return (
        <div className="space-y-2 rounded-sm border border-border p-4 text-sm" aria-label="Training review">
            <p className="font-medium">What happens next</p>
            <p>{review[provider] ?? external}</p>
        </div>
    );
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
    const [selectedProvider, setProvider] = useState("local");
    const [selectedBase, setBase] = useState("");
    const [requestKey, setRequestKey] = useState(() => crypto.randomUUID());
    const providers = allTrainingProviders();
    const provider = activeProvider(selectedProvider, providers, trainingModule);
    const providerCapability = trainingModule?.providers?.[provider];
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
            label={actionLabel(provider)}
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
                label="Execution provider"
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
                {providerHelp(provider)}
            </p>
            {!choices.ready ? (
                <p className="text-sm text-muted-foreground">{providerIssue(providerCapability, provider, choices.task)}</p>
            ) : null}
            <RecordSelect
                name="base_model"
                label="Base model"
                aria-describedby={`${helpId}-base`}
                options={choices.bases.map((name) => ({
                    id: name,
                    name:
                        {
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
            <BaseModelHelp choices={choices} />
            {choices.anomaly || choices.supervised ? (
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
            <TrainingParameters
                key={choices.base}
                anomaly={choices.anomaly}
                baseModel={choices.base}
                task={choices.task}
            />
            <input type="hidden" name="idempotency_key" value={requestKey} />
            <TrainingReview provider={provider} anomaly={choices.anomaly} />
        </OperationForm>
    );
}
