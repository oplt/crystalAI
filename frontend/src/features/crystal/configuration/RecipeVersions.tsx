import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { z } from "zod";
import { crystalApi, type CrystalRecipeVersion } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { ErrorState } from "@/components/Feedback";
import { queryKeys } from "@/lib/queryKeys";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { crystalErrorPresentation } from "../utils";
import { classificationNames, modelFormDisabled, recipeRule, selectedTask } from "./recipeVersionRules";
import { imageSchema } from "./validation";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";
import { recordId, versionTag } from "./validation";
import { ResourceBoundary, ResourceList } from "./ResourceView";

function versionSchema(approvedVersions: ReturnType<typeof useCrystalModels>["approvedVersions"]) {
    return z
        .object({
            version: versionTag,
            model_version_id: recordId,
            max_defects: z.coerce.number().int().min(0).optional(),
            max_anomaly_score: z.coerce.number().min(0).max(1).optional(),
            max_mask_area_px: z.coerce.number().min(0).optional(),
            expected_class: z.string().trim().min(1).optional(),
        })
        .superRefine((input, context) => {
            const selected = approvedVersions.find(({ version }) => version.id === input.model_version_id);
            const task = selected?.version.metadata_json.task ?? selected?.model.task_type ?? "object_detection";
            if (task === "classification" && !input.expected_class) {
                context.addIssue({
                    code: "custom",
                    path: ["expected_class"],
                    message: "Choose the expected classification.",
                });
            }
        })
        .transform(({ max_defects, max_anomaly_score, max_mask_area_px, expected_class, ...input }) => {
            const selected = approvedVersions.find(({ version }) => version.id === input.model_version_id);
            return {
                ...input,
                rules: recipeRule(selectedTask(selected), {
                    max_defects,
                    max_anomaly_score,
                    max_mask_area_px,
                    expected_class,
                }),
            };
        });
}

function TaskRuleFields({ task, expectedClasses }: { task: unknown; expectedClasses: string[] }) {
    if (task === "anomaly") {
        return (
            <TextField
                name="max_anomaly_score"
                label="Maximum anomaly score"
                type="number"
                min={0}
                max={1}
                step={0.01}
                defaultValue="0.5"
                required
            />
        );
    }
    if (task === "segmentation") {
        return (
            <TextField
                name="max_mask_area_px"
                label="Maximum mask area (pixels)"
                type="number"
                min={0}
                step={1}
                defaultValue="0"
                required
            />
        );
    }
    if (task === "classification") {
        return (
            <RecordSelect
                name="expected_class"
                label="Expected classification"
                options={expectedClasses.map((name) => ({ id: name, name }))}
                disabled={!expectedClasses.length}
            />
        );
    }
    return (
        <TextField
            name="max_defects"
            label="Maximum defects"
            type="number"
            min={0}
            step={1}
            defaultValue="0"
            required
        />
    );
}

function RecipeVersionActions({ version }: { version: CrystalRecipeVersion }) {
    const navigate = useNavigate();
    return (
        <>
            {version.status === "draft" ? (
                <OperationForm
                    schema={z.object({})}
                    mutationFn={() => crystalApi.publishRecipeVersion(version.id)}
                    invalidate={[queryKeys.crystal.recipeVersionsAll, queryKeys.crystal.recipes]}
                    label={`Publish ${version.version}`}
                >
                    <p className="text-sm">Publishing makes this version immutable.</p>
                </OperationForm>
            ) : null}
            <OperationForm
                schema={imageSchema}
                mutationFn={({ file }) => crystalApi.testRecipeVersion(version.id, file)}
                invalidate={[queryKeys.crystal.inspectionsAll, queryKeys.crystal.inspectionHistoryAll]}
                label={`Inspect with ${version.version}`}
                onSuccess={(inspection) => navigate(`/crystal/inspections/${encodeURIComponent(inspection.id)}`)}
            >
                <TextField
                    name="file"
                    label={`Test image for ${version.version}`}
                    type="file"
                    accept=".png,.jpg,.jpeg,.bmp,.webp"
                    required
                />
            </OperationForm>
        </>
    );
}

export function RecipeVersions({ recipeId }: { recipeId: string }) {
    const versions = useQuery({
        queryKey: queryKeys.crystal.recipeVersions(recipeId),
        queryFn: ({ signal }) => crystalApi.listRecipeVersions(recipeId, signal),
    });
    return (
        <>
            <RecipeVersionCreator recipeId={recipeId} />
            <SectionCard title="Recipe versions">
                <ResourceBoundary query={versions}>
                    <ResourceList
                        items={versions.data ?? []}
                        render={(version) => (
                            <>
                                <p>
                                    {version.version} — {version.status}
                                </p>
                                <RecipeVersionActions version={version} />
                            </>
                        )}
                    />
                </ResourceBoundary>
            </SectionCard>
        </>
    );
}

function RecipeVersionCreator({ recipeId }: { recipeId: string }) {
    const models = useCrystalModels();
    const [selectedModelVersionId, setSelectedModelVersionId] = useState("");
    const currentSelection = models.approvedVersions.find(
        ({ version }) => version.id === selectedModelVersionId,
    ) ?? models.approvedVersions[0];
    const task = selectedTask(currentSelection);
    const expectedClasses = classificationNames(currentSelection?.version.metadata_json.signature);
    const schema = useMemo(() => versionSchema(models.approvedVersions), [models.approvedVersions]);
    const modelError = crystalErrorPresentation(models.error, "Models unavailable", "Unable to load model versions.");
    return (
        <SectionCard title="Create recipe version">
            <ResourceBoundary query={models.listQuery}>
                <ModelLoadError models={models} error={modelError} />
                <OperationForm
                    schema={schema}
                    mutationFn={(input) => crystalApi.createRecipeVersion(recipeId, input)}
                    invalidate={[queryKeys.crystal.recipeVersions(recipeId)]}
                    label="Create recipe version"
                    disabled={modelFormDisabled(models)}
                >
                    <TextField name="version" label="Version" required maxLength={64} />
                    <RecordSelect
                        name="model_version_id"
                        label="Approved model version"
                        value={currentSelection?.version.id ?? ""}
                        onChange={(event) => setSelectedModelVersionId(event.target.value)}
                        options={models.approvedVersions.map(({ model, version }) => ({
                            id: version.id,
                            name: `${model.name} (${model.task_type}) — ${version.version}`,
                        }))}
                    />
                    <TaskRuleFields task={task} expectedClasses={expectedClasses} />
                    <p className="text-sm text-muted-foreground">
                        Approved detection, anomaly, classification, and segmentation models can be used.
                    </p>
                </OperationForm>
            </ResourceBoundary>
        </SectionCard>
    );
}

function ModelLoadError({
    models,
    error,
}: {
    models: ReturnType<typeof useCrystalModels>;
    error: ReturnType<typeof crystalErrorPresentation>;
}) {
    if (!models.isError) return null;
    return (
        <ErrorState
            title={error.title}
            description={error.description}
            actionLabel="Retry"
            onRetry={() => void models.refetch()}
        />
    );
}
