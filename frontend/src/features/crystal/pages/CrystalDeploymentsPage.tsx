import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Rocket } from "lucide-react";
import { z } from "zod";
import { crystalApi } from "@/api/crystal";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect } from "../configuration/OperationForm";
import { recordId } from "../configuration/validation";
import { ResourceBoundary, ResourceList, ResourcePage } from "../configuration/ResourceView";

function selectedRecipeId(recipes: { id: string }[] = [], selected: string) {
    return recipes.some((item) => item.id === selected) ? selected : (recipes[0]?.id ?? "");
}

function publishedVersions(versions: import("@/api/crystal").CrystalRecipeVersion[] = []) {
    return versions.filter((version) => version.status === "published");
}

export default function CrystalDeploymentsPage() {
    const [recipeId, setRecipeId] = useState("");
    const deployments = useQuery({
        queryKey: queryKeys.crystal.deployments,
        queryFn: ({ signal }) => crystalApi.listDeployments(signal),
    });
    const stations = useQuery({
        queryKey: queryKeys.crystal.stations(),
        queryFn: ({ signal }) => crystalApi.listStations(signal),
    });
    const recipes = useQuery({
        queryKey: queryKeys.crystal.recipes,
        queryFn: ({ signal }) => crystalApi.listRecipes(signal),
    });
    const activeId = selectedRecipeId(recipes.data, recipeId);
    const versions = useQuery({
        queryKey: queryKeys.crystal.recipeVersions(activeId),
        queryFn: ({ signal }) => crystalApi.listRecipeVersions(activeId, signal),
        enabled: !!activeId,
    });
    const published = publishedVersions(versions.data);
    return (
        <ResourcePage
            title="Deployments"
            description="Activate a published recipe on a station. Activation replaces its current deployment."
            icon={Rocket}
        >
            <ResourceBoundary query={deployments}>
                <ResourceBoundary query={stations}>
                    <ResourceBoundary query={recipes}>
                        <ResponsiveCardGrid columns={2}>
                            <SectionCard title="Activate deployment">
                                <RecordSelect
                                    name="recipe"
                                    label="Recipe"
                                    options={recipes.data ?? []}
                                    value={activeId}
                                    onChange={(event) => setRecipeId(event.target.value)}
                                />
                                <ResourceBoundary query={versions}>
                                    <OperationForm
                                        key={activeId}
                                        schema={z.object({ station_id: recordId, recipe_version_id: recordId })}
                                        mutationFn={crystalApi.activateDeployment}
                                        invalidate={[queryKeys.crystal.deployments, queryKeys.crystal.camerasAll]}
                                        label="Activate deployment"
                                        disabled={!stations.data?.length || !published.length}
                                    >
                                        <RecordSelect name="station_id" label="Station" options={stations.data ?? []} />
                                        <RecordSelect
                                            name="recipe_version_id"
                                            label="Published recipe version"
                                            options={published.map((version) => ({
                                                id: version.id,
                                                name: version.version,
                                            }))}
                                        />
                                        {!stations.data?.length ? (
                                            <p className="text-sm">Create a station before activation.</p>
                                        ) : null}
                                        {!published.length ? (
                                            <p className="text-sm">Publish a recipe version before activation.</p>
                                        ) : null}
                                    </OperationForm>
                                </ResourceBoundary>
                            </SectionCard>
                            <SectionCard title="Deployment history">
                                <ResourceList
                                    items={deployments.data ?? []}
                                    render={(item) => (
                                        <>
                                            <p>
                                                {stations.data?.find((station) => station.id === item.station_id)
                                                    ?.name ?? item.station_id}{" "}
                                                — {item.status}
                                            </p>
                                            <p className="text-sm text-muted-foreground">
                                                Recipe version: {item.recipe_version_id}
                                            </p>
                                            {item.status === "active" && item.previous_recipe_version_id ? (
                                                <OperationForm
                                                    schema={z.object({})}
                                                    mutationFn={() => crystalApi.rollbackDeployment(item.id)}
                                                    invalidate={[
                                                        queryKeys.crystal.deployments,
                                                        queryKeys.crystal.camerasAll,
                                                    ]}
                                                    label="Roll back deployment"
                                                >
                                                    <p className="text-sm">
                                                        Restore the previous recipe version on this station.
                                                    </p>
                                                </OperationForm>
                                            ) : null}
                                        </>
                                    )}
                                />
                            </SectionCard>
                        </ResponsiveCardGrid>
                    </ResourceBoundary>
                </ResourceBoundary>
            </ResourceBoundary>
        </ResourcePage>
    );
}
