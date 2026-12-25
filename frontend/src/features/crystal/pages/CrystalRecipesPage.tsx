import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Workflow } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { queryKeys } from "@/lib/queryKeys";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalProjects } from "../hooks/useCrystalProjects";
import { useCrystalModels } from "../hooks/useCrystalModels";

export default function CrystalRecipesPage() {
    const { projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const modelsQuery = useCrystalModels(projectId);
    const queryClient = useQueryClient();
    const [name, setName] = useState("");
    const [description, setDescription] = useState("");
    const [recipeId, setRecipeId] = useState("");
    const [modelVersionId, setModelVersionId] = useState("");
    const [version, setVersion] = useState("1.0.0");
    const recipesQuery = useQuery({
        queryKey: queryKeys.crystal.overview(projectId),
        queryFn: ({ signal }) => crystalApi.listRecipes(projectId || undefined, signal),
        enabled: Boolean(projectId),
    });
    const createRecipe = useMutation({ mutationFn: () => crystalApi.createRecipe({ project_id: projectId, name, description: description || null }), onSuccess: async () => { setName(""); setDescription(""); await queryClient.invalidateQueries({ queryKey: queryKeys.crystal.overview(projectId) }); } });
    const createVersion = useMutation({ mutationFn: () => crystalApi.createRecipeVersion(recipeId, { version, model_version_id: modelVersionId, preprocessing: {}, regions_of_interest: [], rules: [], timeout_settings: { timeout_ms: 30000 }, evidence_retention: { retention_days: 30 } }), onSuccess: async () => queryClient.invalidateQueries({ queryKey: queryKeys.crystal.overview(projectId) }) });
    function submit(event: FormEvent) { event.preventDefault(); if (projectId && name.trim()) createRecipe.mutate(); }
    const approvedVersions = modelsQuery.details.flatMap((model) => model.versions.filter((item) => item.status === "approved"));
    return (
        <PageShell width="wide">
            <PageHeader title="Inspection recipes" description="Configure immutable quality criteria from approved models." icon={<Workflow aria-hidden="true" />} />
            <CrystalWorkspaceNav />
            <Stack gap="lg">
                <ProjectScope projects={projects} projectId={selectedProjectId} onProjectChange={setSelectedProjectId} />
                {projectId ? (
                    <SectionCard title="Recipe configuration">
                        <form className="grid gap-4 md:grid-cols-2" onSubmit={submit}>
                            <Field><FieldLabel htmlFor="recipe-name">Name</FieldLabel><Input id="recipe-name" value={name} onChange={(e) => setName(e.target.value)} required /></Field>
                            <Field><FieldLabel htmlFor="recipe-description">Description</FieldLabel><Textarea id="recipe-description" value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
                            <Button type="submit" disabled={!name.trim() || createRecipe.isPending}>Create draft</Button>
                        </form>
                    </SectionCard>
                ) : null}
                <QueryBoundary isLoading={recipesQuery.isLoading} isError={recipesQuery.isError} error={recipesQuery.error} loadingFallback={<LoadingState label="Loading recipes" />} errorTitle="Recipes unavailable" onRetry={() => void recipesQuery.refetch()}>
                    {recipesQuery.data?.length ? (
                        <SectionCard title="Draft and published recipes">
                            <div className="grid gap-3">{recipesQuery.data.map((recipe) => (
                                <SectionCard key={recipe.id} compact title={recipe.name} titleAs="h3" action={<span className="text-xs capitalize">{recipe.status}</span>}>
                                    <Button type="button" size="sm" variant="outline" onClick={() => setRecipeId(recipe.id)}>Configure version</Button>
                                </SectionCard>
                            ))}</div>
                        </SectionCard>
                    ) : projectId ? <EmptyState icon={<Workflow aria-hidden="true" />} title="No recipes configured" description="Create a recipe and add an immutable version." /> : null}
                </QueryBoundary>
                {recipeId ? <SectionCard title="Create recipe version" description="Versions can only reference approved model versions and cannot be edited after publication.">
                    <div className="grid gap-4 md:grid-cols-2">
                        <Field><FieldLabel htmlFor="recipe-version">Version</FieldLabel><Input id="recipe-version" value={version} onChange={(e) => setVersion(e.target.value)} /></Field>
                        <Field><FieldLabel htmlFor="approved-model">Approved model version</FieldLabel><NativeSelect id="approved-model" value={modelVersionId} onChange={(e) => setModelVersionId(e.target.value)}><option value="">Select model version</option>{approvedVersions.map((item) => <option key={item.id} value={item.id}>{item.version}</option>)}</NativeSelect></Field>
                        <Button type="button" disabled={!modelVersionId || createVersion.isPending} onClick={() => createVersion.mutate()}>Create immutable version</Button>
                    </div>
                </SectionCard> : null}
            </Stack>
        </PageShell>
    );
}
