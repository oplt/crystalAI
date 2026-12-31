import { TextField } from "../configuration/OperationForm";
import { FormGrid } from "@/components/ui/FormGrid";

function imageSizeLimits(anomaly: boolean, baseModel: string, task: string) {
    if (anomaly) return { initial: baseModel === "crystal_conv_autoencoder" ? "64" : "256", max: 1024 };
    if (["classification", "semantic_segmentation"].includes(task)) return { initial: "128", max: 512 };
    return { initial: "640", max: 4096 };
}

export function TrainingParameters({
    fineTune = false,
    anomaly,
    baseModel,
    task,
}: {
    fineTune?: boolean;
    anomaly: boolean;
    baseModel: string;
    task: string;
}) {
    const patchcore = baseModel === "patchcore";
    const size = imageSizeLimits(anomaly, baseModel, task);
    return (
        <div className="space-y-4">
            <FormGrid columns="2" className="sm:grid-cols-2">
                {patchcore ? (
                    <input type="hidden" name="epochs" value="1" />
                ) : (
                    <TextField
                        name="epochs"
                        label={anomaly ? "Training steps" : "Epochs"}
                        type="number"
                        defaultValue={fineTune ? "20" : "10"}
                        min={1}
                        max={1000}
                    />
                )}
                <TextField
                    name="image_size"
                    label="Image size"
                    type="number"
                    defaultValue={size.initial}
                    min={32}
                    max={size.max}
                />
            </FormGrid>
            <details className="rounded-sm border border-border p-3">
                <summary className="cursor-pointer text-sm font-medium">Advanced options</summary>
                <div className="space-y-4 pt-4">
                    {!anomaly ? (
                        <>
                            <TextField
                                name="batch_size"
                                label="Batch size"
                                type="number"
                                defaultValue="16"
                                min={1}
                                max={1024}
                            />
                            <TextField
                                name="learning_rate"
                                label="Learning rate"
                                type="number"
                                step="0.0001"
                                defaultValue={fineTune ? "0.0001" : "0.001"}
                                min={0.0001}
                                max={1}
                            />
                        </>
                    ) : (
                        <p className="text-sm text-muted-foreground">
                            EfficientAD uses a fixed learning rate of 0.001; PatchCore builds a feature memory in one
                            pass.
                        </p>
                    )}
                    <TextField name="seed" label="Seed" type="number" defaultValue="42" min={0} max={2 ** 31 - 1} />
                    <p className="text-sm text-muted-foreground">
                        Keep the same seed to make repeated runs reproducible.
                    </p>
                </div>
            </details>
        </div>
    );
}
