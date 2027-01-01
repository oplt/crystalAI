import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { RecordSelect, TextField } from "../configuration/OperationForm";

function checkpointStatus(pending: boolean, error: boolean, count: number) {
    if (pending) return "Loading checkpoints…";
    if (error) return "Could not load compatible checkpoints.";
    if (!count) return "No inspected checkpoint matches this dataset. ONNX-only versions cannot initialize training.";
    return "Choose a compatible checkpoint";
}

export function TrainingInitialization({
    initMode,
    onInitModeChange,
    datasetVersionId,
    sourceVersionId,
    onSourceChange,
    freezeLayers,
    onFreezeLayersChange,
}: {
    initMode: string;
    onInitModeChange: (value: string) => void;
    datasetVersionId?: string;
    sourceVersionId: string;
    onSourceChange: (id: string, base: string) => void;
    freezeLayers: string;
    onFreezeLayersChange: (value: string) => void;
}) {
    const checkpoints = useQuery({
        queryKey: [...queryKeys.crystal.training, "eligible-checkpoints", datasetVersionId],
        queryFn: ({ signal }) => crystalApi.listEligibleCheckpoints(datasetVersionId, signal),
        enabled: initMode === "finetune" && Boolean(datasetVersionId),
    });
    const items = checkpoints.data?.items ?? [];
    const selected = items.find((item) => item.version_id === sourceVersionId);
    const status = checkpointStatus(checkpoints.isPending, checkpoints.isError, items.length);
    const unavailable = [checkpoints.isPending, checkpoints.isError, !items.length].some(Boolean);
    useEffect(() => {
        if (sourceVersionId && (!selected || checkpoints.isError)) onSourceChange("", "");
    }, [sourceVersionId, selected, checkpoints.isError, onSourceChange]);
    return (
        <>
            <RecordSelect
                name="init_mode"
                label="Initialization mode"
                value={initMode}
                onChange={(event) => onInitModeChange(event.target.value)}
                options={[
                    { id: "base", name: "Train from approved base" },
                    { id: "finetune", name: "Fine-tune from retained checkpoint" },
                ]}
            />
            <p className="text-sm text-muted-foreground">
                Resume requires saved optimizer and scheduler state and is not yet available.
            </p>
            {initMode === "finetune" && (
                <>
                    <RecordSelect
                        name="source_model_version_id"
                        label="Source checkpoint"
                        options={items.map((item) => ({
                            id: item.version_id,
                            name: `${item.model_name} · ${item.version}`,
                        }))}
                        value={selected?.version_id ?? ""}
                        disabled={unavailable}
                        placeholder={status}
                        onChange={(event) => {
                            const item = items.find((item) => item.version_id === event.target.value);
                            onSourceChange(item?.version_id ?? "", item?.base_model ?? "");
                        }}
                    />
                    <p role={checkpoints.isError ? "alert" : "status"}>{status}</p>
                    {selected?.base_model.endsWith(".pt") ? (
                        <TextField
                            name="freeze_layers"
                            label="Freeze layers (optional)"
                            type="number"
                            min={0}
                            max={1000}
                            value={freezeLayers}
                            onChange={(event) => onFreezeLayersChange(event.target.value)}
                        />
                    ) : null}
                    <p className="text-sm text-muted-foreground">
                        Fine-tuning starts a new optimizer. A different class count adapts a supported classification or
                        detection head. With the same class count, IDs and names must match.
                    </p>
                </>
            )}
        </>
    );
}
