import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { z } from "zod";
import { crystalApi, type CrystalRecipeVersion } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { ErrorState } from "@/components/Feedback";
import { queryKeys } from "@/lib/queryKeys";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { crystalErrorPresentation } from "../utils";
import { imageSchema } from "./validation";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";
import { recordId, versionTag } from "./validation";
import { ResourceBoundary, ResourceList } from "./ResourceView";

const versionSchema = z
    .object({
        version: versionTag,
        model_version_id: recordId,
        max_defects: z.coerce.number().int().min(0),
    })
    .transform(({ max_defects, ...input }) => ({
        ...input,
        rules: [{ rule_type: "max_defects" as const, max_count: max_defects, decision_on_fail: "FAIL" as const }],
    }));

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
    const models = useCrystalModels();
    const modelError = crystalErrorPresentation(models.error, "Models unavailable", "Unable to load model versions.");
    return (
        <>
            <SectionCard title="Create recipe version">
                <ResourceBoundary query={models.listQuery}>
                    {models.isError ? (
                        <ErrorState
                            title={modelError.title}
                            description={modelError.description}
                            actionLabel="Retry"
                            onRetry={() => void models.refetch()}
                        />
                    ) : null}
                    <OperationForm
                        schema={versionSchema}
                        mutationFn={(input) => crystalApi.createRecipeVersion(recipeId, input)}
                        invalidate={[queryKeys.crystal.recipeVersions(recipeId)]}
                        label="Create recipe version"
                        disabled={models.isLoading || models.isError || !models.approvedVersions.length}
                    >
                        <TextField name="version" label="Version" required maxLength={64} />
                        <RecordSelect
                            name="model_version_id"
                            label="Approved model version"
                            options={models.approvedVersions.map(({ model, version }) => ({
                                id: version.id,
                                name: `${model.name} — ${version.version}`,
                            }))}
                        />
                        <TextField
                            name="max_defects"
                            label="Maximum defects"
                            type="number"
                            min={0}
                            step={1}
                            defaultValue="0"
                            required
                        />
                        <p className="text-sm text-muted-foreground">
                            An approved model is required. Advanced vision providers are not available.
                        </p>
                    </OperationForm>
                </ResourceBoundary>
            </SectionCard>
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
