import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Box } from "lucide-react";
import { crystalApi, type CrystalModel } from "@/api/crystal";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { ModelListSection } from "../components/ModelList";
import { DatasetActionDialog } from "../configuration/DatasetPresentation";
import { OperationForm, RecordSelect, TextField } from "../configuration/OperationForm";
import { modelSchema } from "../configuration/validation";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { MODEL_TASK_TYPES } from "../modelUtils";
import { crystalErrorPresentation } from "../utils";

function DeleteModelDialog({
    target,
    onClose,
    onConfirm,
    pending,
    error,
}: {
    target: CrystalModel | null;
    onClose: () => void;
    onConfirm: () => void;
    pending: boolean;
    error: unknown;
}) {
    return (
        <AlertDialog open={target !== null} onOpenChange={(open) => !open && onClose()}>
            <AlertDialogContent>
                <AlertDialogTitle>Delete model?</AlertDialogTitle>
                <AlertDialogDescription>
                    This will permanently delete <strong>{target?.name}</strong> and all its versions. This action
                    cannot be undone.
                </AlertDialogDescription>
                <div className="flex gap-2 justify-end">
                    <AlertDialogClose render={<Button variant="outline" />}>Cancel</AlertDialogClose>
                    <AlertDialogClose
                        render={
                            <Button variant="destructive" disabled={pending} onClick={onConfirm}>
                                {pending ? "Deleting…" : "Delete"}
                            </Button>
                        }
                    />
                </div>
                {error ? (
                    <p className="text-sm text-destructive">
                        {crystalErrorPresentation(error, "Delete failed", "Try again.").description}
                    </p>
                ) : null}
            </AlertDialogContent>
        </AlertDialog>
    );
}

export default function CrystalModelsPage() {
    const queryClient = useQueryClient();
    const modelsQuery = useCrystalModels();
    const [deleteTarget, setDeleteTarget] = useState<CrystalModel | null>(null);

    async function invalidateModels() {
        await Promise.all([
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.modelsAll }),
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.modelAll }),
        ]);
    }

    const deleteMutation = useMutation({
        mutationFn: (modelId: string) => crystalApi.deleteModel(modelId),
        onSuccess: async () => {
            setDeleteTarget(null);
            await invalidateModels();
        },
    });

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <PageHeader
                    title="Models"
                    description="Register object-detection, anomaly, binary-segmentation or classification models. Upload ONNX artifacts for every task; trusted Ultralytics checkpoints are supported for detection and classification."
                    icon={<Box aria-hidden="true" />}
                    primaryAction={
                        <div className="flex gap-2">
                            <Button type="button" variant="ghost" onClick={() => void modelsQuery.refetch()}>
                                Refresh
                            </Button>
                            <DatasetActionDialog
                                title="New model"
                                description="Register a model entry with a name and task type."
                            >
                                {(close) => (
                                    <OperationForm
                                        schema={modelSchema}
                                        mutationFn={(input) =>
                                            crystalApi.createModel({
                                                name: input.name,
                                                task_type: input.task_type,
                                                description: input.description || null,
                                            })
                                        }
                                        invalidate={[queryKeys.crystal.modelsAll, queryKeys.crystal.modelAll]}
                                        label="Create model"
                                        onSuccess={close}
                                    >
                                        <TextField name="name" label="Name" required maxLength={128} />
                                        <RecordSelect
                                            name="task_type"
                                            label="Task type"
                                            options={MODEL_TASK_TYPES}
                                            required
                                        />
                                        <TextField name="description" label="Description (optional)" maxLength={2000} />
                                    </OperationForm>
                                )}
                            </DatasetActionDialog>
                        </div>
                    }
                />
                <ModelListSection
                    models={modelsQuery.models}
                    details={modelsQuery.details}
                    loading={modelsQuery.isLoading}
                    error={modelsQuery.error}
                    onRetry={() => void modelsQuery.refetch()}
                    onChanged={invalidateModels}
                    onDelete={setDeleteTarget}
                />
            </Stack>
            <DeleteModelDialog
                target={deleteTarget}
                onClose={() => {
                    setDeleteTarget(null);
                    deleteMutation.reset();
                }}
                onConfirm={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
                pending={deleteMutation.isPending}
                error={deleteMutation.error}
            />
        </PageShell>
    );
}
