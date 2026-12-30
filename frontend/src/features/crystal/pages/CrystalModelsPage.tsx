import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Box, Trash2 } from "lucide-react";
import { crystalApi, type CrystalModel } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { queryKeys } from "@/lib/queryKeys";
import { ModelVersionPanel } from "../components/ModelVersionPanel";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { DatasetActionDialog } from "../configuration/DatasetPresentation";
import { OperationForm, RecordSelect, TextField } from "../configuration/OperationForm";
import { modelSchema } from "../configuration/validation";
import { crystalErrorPresentation } from "../utils";

const TASK_TYPE_OPTIONS = [
    { id: "object_detection", name: "Object detection" },
    { id: "anomaly", name: "Anomaly detection" },
    { id: "classification", name: "Classification" },
    { id: "segmentation", name: "Segmentation" },
];

function ModelListItem({
    model,
    active,
    onSelect,
    onDelete,
}: {
    model: CrystalModel;
    active: boolean;
    onSelect: () => void;
    onDelete: () => void;
}) {
    return (
        <li className="flex items-center gap-1">
            <button
                type="button"
                aria-current={active ? "true" : undefined}
                onClick={onSelect}
                className={`flex-1 rounded-md border px-3 py-2 text-left focus-visible:outline-2 ${
                    active ? "border-primary bg-muted" : "border-transparent hover:bg-muted"
                }`}
            >
                <span className="block truncate font-medium">{model.name}</span>
                <span className="block text-xs text-muted-foreground">
                    {model.task_type.replaceAll("_", " ")}
                </span>
            </button>
            <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label={`Delete ${model.name}`}
                className="shrink-0"
                onClick={onDelete}
            >
                <Trash2 className="size-4" />
            </Button>
        </li>
    );
}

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
    const [selectedId, setSelectedId] = useState("");
    const [search, setSearch] = useState("");
    const [deleteTarget, setDeleteTarget] = useState<CrystalModel | null>(null);

    const { models, details } = modelsQuery;
    const activeId = selectedId || models[0]?.id || "";
    const selectedModel = details.find((model) => model.id === activeId);
    const visibleModels = models.filter((model) => model.name.toLowerCase().includes(search.trim().toLowerCase()));
    const modelsError = crystalErrorPresentation(
        modelsQuery.error,
        "Model registry unavailable",
        "Could not load models and versions.",
    );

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
            setSelectedId("");
            await invalidateModels();
        },
    });

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <PageHeader
                    title="Models"
                    description="Upload ONNX models or Ultralytics YOLO checkpoints, then validate and approve versions for use."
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
                                        onSuccess={(model) => {
                                            close();
                                            setSelectedId(model.id);
                                        }}
                                    >
                                        <TextField name="name" label="Name" required maxLength={128} />
                                        <RecordSelect
                                            name="task_type"
                                            label="Task type"
                                            options={TASK_TYPE_OPTIONS}
                                            required
                                        />
                                        <TextField name="description" label="Description (optional)" maxLength={2000} />
                                    </OperationForm>
                                )}
                            </DatasetActionDialog>
                        </div>
                    }
                />
                <QueryBoundary
                    isLoading={modelsQuery.isLoading}
                    isError={modelsQuery.isError}
                    error={modelsQuery.error}
                    errorTitle={modelsError.title}
                    errorDescription={modelsError.description}
                    onRetry={() => void modelsQuery.refetch()}
                    loadingFallback={<LoadingState label="Loading models and versions" />}
                >
                    <div className="grid items-start gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
                        <SectionCard title={`Your models (${models.length})`}>
                            <Stack gap="md">
                                {models.length > 5 ? (
                                    <Input
                                        type="search"
                                        aria-label="Search models"
                                        placeholder="Search models"
                                        value={search}
                                        onChange={(event) => setSearch(event.target.value)}
                                    />
                                ) : null}
                                <ul className="flex max-h-96 flex-col gap-1 overflow-y-auto">
                                    {visibleModels.map((model) => (
                                        <ModelListItem
                                            key={model.id}
                                            model={model}
                                            active={model.id === activeId}
                                            onSelect={() => setSelectedId(model.id)}
                                            onDelete={() => setDeleteTarget(model)}
                                        />
                                    ))}
                                </ul>
                                {!visibleModels.length ? (
                                    <p className="text-sm text-muted-foreground">
                                        {models.length ? "No model matches your search." : "No models yet."}
                                    </p>
                                ) : null}
                            </Stack>
                        </SectionCard>
                        {selectedModel ? (
                            <ModelVersionPanel
                                key={selectedModel.id}
                                model={selectedModel}
                                onChanged={invalidateModels}
                            />
                        ) : (
                            <SectionCard title="Versions">
                                <EmptyState
                                    icon={<Box aria-hidden="true" />}
                                    title="Versions not loaded"
                                    description="Refresh, or select another model."
                                />
                            </SectionCard>
                        )}
                    </div>
                </QueryBoundary>
            </Stack>
            <DeleteModelDialog
                target={deleteTarget}
                onClose={() => setDeleteTarget(null)}
                onConfirm={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
                pending={deleteMutation.isPending}
                error={deleteMutation.error}
            />
        </PageShell>
    );
}
