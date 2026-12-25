import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Box } from "lucide-react";
import { crystalApi, type CrystalModel, type CrystalModelDetail } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { NativeSelect } from "@/components/ui/native-select";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { queryKeys } from "@/lib/queryKeys";
import { CreateModelForm } from "../components/CreateModelForm";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ModelVersionPanel, type VersionAction } from "../components/ModelVersionPanel";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { useCrystalProjects } from "../hooks/useCrystalProjects";
import { crystalErrorPresentation } from "../utils";

function mutationMessage(error: unknown, title: string, fallback: string) {
    return error ? crystalErrorPresentation(error, title, fallback).description : null;
}

function getActiveModelId(selectedId: string, models: readonly CrystalModel[]) {
    return selectedId || models[0]?.id || "";
}

function findModel(details: readonly CrystalModelDetail[], modelId: string) {
    return details.find((model) => model.id === modelId) ?? null;
}

function versionsArePending(uploadPending: boolean, lifecyclePending: boolean) {
    return uploadPending || lifecyclePending;
}

async function runLifecycleAction(action: VersionAction, versionId: string) {
    if (action === "validate") return crystalApi.validateModelVersion(versionId);
    if (action === "approve") return crystalApi.approveModelVersion(versionId);
    return crystalApi.archiveModelVersion(versionId);
}

export default function CrystalModelsPage() {
    const queryClient = useQueryClient();
    const { overviewQuery, projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const modelsQuery = useCrystalModels(projectId);
    const [selectedModelId, setSelectedModelId] = useState("");
    const [name, setName] = useState("");
    const [taskType, setTaskType] = useState("object_detection");
    const [description, setDescription] = useState("");
    const [file, setFile] = useState<File | null>(null);
    const [versionTag, setVersionTag] = useState("1.0.0");
    const [metadata, setMetadata] = useState("{}");
    const [createError, setCreateError] = useState<string | null>(null);
    const [versionError, setVersionError] = useState<string | null>(null);
    const activeModelId = getActiveModelId(selectedModelId, modelsQuery.models);
    const selectedModel = findModel(modelsQuery.details, activeModelId);

    async function invalidateModels() {
        await Promise.all([
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.modelsAll }),
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.modelAll }),
        ]);
    }

    const createMutation = useMutation({
        mutationFn: (input: { name: string; taskType: string; description: string }) =>
            crystalApi.createModel({
                project_id: projectId,
                name: input.name,
                task_type: input.taskType,
                description: input.description || null,
            }),
        onSuccess: async (created) => {
            setSelectedModelId(created.id);
            setName("");
            await invalidateModels();
        },
    });
    const uploadMutation = useMutation({
        mutationFn: (input: { modelId: string; file: File; versionTag: string; metadata: string }) => {
            const formData = new FormData();
            formData.append("version", input.versionTag);
            formData.append("format", "onnx");
            formData.append("metadata", input.metadata);
            formData.append("file", input.file);
            return crystalApi.uploadModelVersion(input.modelId, formData);
        },
        onSuccess: async () => {
            setFile(null);
            await invalidateModels();
        },
    });
    const lifecycleMutation = useMutation({
        mutationFn: (input: { action: VersionAction; versionId: string }) =>
            runLifecycleAction(input.action, input.versionId),
        onSuccess: invalidateModels,
    });

    const overviewError = crystalErrorPresentation(
        overviewQuery.error,
        "Crystal workspace unavailable",
        "Could not load accessible projects.",
    );
    const modelsError = crystalErrorPresentation(
        modelsQuery.error,
        "Model registry unavailable",
        "Could not load models and versions.",
    );
    const versionPending = versionsArePending(uploadMutation.isPending, lifecycleMutation.isPending);

    function changeProject(nextProjectId: string) {
        setSelectedProjectId(nextProjectId);
        setSelectedModelId("");
        setCreateError(null);
        setVersionError(null);
    }

    function createModel(event: FormEvent) {
        event.preventDefault();
        setCreateError(null);
        if (!projectId || !name.trim() || !taskType.trim()) {
            setCreateError("Select a project and provide a model name and task type.");
            return;
        }
        createMutation.mutate({ name: name.trim(), taskType: taskType.trim(), description: description.trim() });
    }

    function uploadVersion(event: FormEvent) {
        event.preventDefault();
        setVersionError(null);
        if (!selectedModel || !file || !versionTag.trim()) {
            setVersionError("Select a model, artifact, and version tag.");
            return;
        }
        let parsed: unknown;
        try {
            parsed = JSON.parse(metadata);
        } catch {
            setVersionError("Runtime metadata must be valid JSON.");
            return;
        }
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
            setVersionError("Runtime metadata must be a JSON object.");
            return;
        }
        uploadMutation.mutate({ modelId: selectedModel.id, file, versionTag: versionTag.trim(), metadata });
    }

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title="Crystal model registry"
                    description="Register project-scoped ONNX models and manage immutable versions."
                    icon={<Box aria-hidden="true" />}
                    primaryAction={
                        <Button type="button" variant="outline" onClick={() => void modelsQuery.refetch()}>
                            Refresh models
                        </Button>
                    }
                />
                <QueryBoundary
                    isLoading={overviewQuery.isLoading}
                    isError={overviewQuery.isError}
                    error={overviewQuery.error}
                    errorTitle={overviewError.title}
                    errorDescription={overviewError.description}
                    onRetry={() => void overviewQuery.refetch()}
                    loadingFallback={<LoadingState label="Loading model registry" />}
                >
                    {!projects.length ? (
                        <EmptyState
                            icon={<Box aria-hidden="true" />}
                            title="No accessible projects"
                            description="Create or join a project before registering a model."
                        />
                    ) : (
                        <QueryBoundary
                            isLoading={modelsQuery.isLoading}
                            isError={modelsQuery.isError}
                            error={modelsQuery.error}
                            errorTitle={modelsError.title}
                            errorDescription={modelsError.description}
                            onRetry={() => void modelsQuery.refetch()}
                            loadingFallback={<LoadingState label="Loading models and versions" />}
                        >
                            <Stack gap="lg">
                                <SectionCard
                                    title="Register a model"
                                    description="Create a logical model entry in the selected project."
                                >
                                    <Stack gap="md">
                                        <ProjectScope
                                            projects={projects}
                                            projectId={selectedProjectId}
                                            onProjectChange={changeProject}
                                            disabled={createMutation.isPending}
                                        />
                                        <CreateModelForm
                                            name={name}
                                            taskType={taskType}
                                            description={description}
                                            onNameChange={setName}
                                            onTaskTypeChange={setTaskType}
                                            onDescriptionChange={setDescription}
                                            onSubmit={createModel}
                                            pending={createMutation.isPending}
                                            error={
                                                createError ??
                                                mutationMessage(
                                                    createMutation.error,
                                                    "Could not register model",
                                                    "The model could not be created.",
                                                )
                                            }
                                        />
                                    </Stack>
                                </SectionCard>
                                <SectionCard
                                    title="Registered models"
                                    description="Select a model to manage its versions."
                                >
                                    <FieldGroup>
                                        <Field>
                                            <FieldLabel htmlFor="crystal-registered-model">Registered model</FieldLabel>
                                            <NativeSelect
                                                id="crystal-registered-model"
                                                value={activeModelId}
                                                onChange={(event) => setSelectedModelId(event.target.value)}
                                            >
                                                {!modelsQuery.models.length ? (
                                                    <option value="">No models registered</option>
                                                ) : null}
                                                {modelsQuery.models.map((model) => (
                                                    <option key={model.id} value={model.id}>
                                                        {model.name}
                                                    </option>
                                                ))}
                                            </NativeSelect>
                                        </Field>
                                    </FieldGroup>
                                </SectionCard>
                                {selectedModel ? (
                                    <ModelVersionPanel
                                        model={selectedModel}
                                        file={file}
                                        onFileChange={setFile}
                                        versionTag={versionTag}
                                        onVersionTagChange={setVersionTag}
                                        metadata={metadata}
                                        onMetadataChange={setMetadata}
                                        onUpload={uploadVersion}
                                        onAction={(action, versionId) =>
                                            lifecycleMutation.mutate({ action, versionId })
                                        }
                                        pending={versionPending}
                                        error={
                                            versionError ??
                                            mutationMessage(
                                                uploadMutation.error ?? lifecycleMutation.error,
                                                "Model version request failed",
                                                "The model version request failed.",
                                            )
                                        }
                                    />
                                ) : (
                                    <SectionCard title="Model versions">
                                        <EmptyState
                                            icon={<Box aria-hidden="true" />}
                                            title="No model selected"
                                            description="Register a model or select an existing model to manage versions."
                                        />
                                    </SectionCard>
                                )}
                            </Stack>
                        </QueryBoundary>
                    )}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
