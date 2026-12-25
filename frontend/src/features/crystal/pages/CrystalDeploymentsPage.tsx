import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Rocket } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { NativeSelect } from "@/components/ui/native-select";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalProjects } from "../hooks/useCrystalProjects";

export default function CrystalDeploymentsPage() {
    const { projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const [stationId, setStationId] = useState("");
    const [recipeVersionId, setRecipeVersionId] = useState("");
    const stations = useQuery({ queryKey: ["crystal", "stations", projectId], queryFn: ({ signal }) => crystalApi.listStations(projectId || undefined, signal), enabled: Boolean(projectId) });
    const deployments = useQuery({ queryKey: ["crystal", "deployments", projectId], queryFn: ({ signal }) => crystalApi.listDeployments(projectId || undefined, signal), enabled: Boolean(projectId) });
    const activate = useMutation({ mutationFn: () => crystalApi.activateDeployment({ project_id: projectId, station_id: stationId, recipe_version_id: recipeVersionId }), onSuccess: () => void deployments.refetch() });
    return (
        <PageShell width="wide">
            <PageHeader title="Deployments" description="Activate published recipe versions on inspection stations." icon={<Rocket aria-hidden="true" />} />
            <CrystalWorkspaceNav />
            <Stack gap="lg">
                <ProjectScope projects={projects} projectId={selectedProjectId} onProjectChange={setSelectedProjectId} />
                {projectId ? <SectionCard title="Activate recipe"><div className="grid gap-4 md:grid-cols-2">
                    <Field><FieldLabel htmlFor="deployment-station">Station</FieldLabel><NativeSelect id="deployment-station" value={stationId} onChange={(e) => setStationId(e.target.value)}><option value="">Select station</option>{stations.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</NativeSelect></Field>
                    <Field><FieldLabel htmlFor="deployment-version">Published recipe version ID</FieldLabel><NativeSelect id="deployment-version" value={recipeVersionId} onChange={(e) => setRecipeVersionId(e.target.value)}><option value="">Select or enter version</option>{recipeVersionId ? <option value={recipeVersionId}>{recipeVersionId}</option> : null}</NativeSelect></Field>
                    <Button type="button" disabled={!stationId || !recipeVersionId || activate.isPending} onClick={() => activate.mutate()}>Activate deployment</Button>
                </div></SectionCard> : null}
                <QueryBoundary isLoading={deployments.isLoading} isError={deployments.isError} error={deployments.error} loadingFallback={<LoadingState label="Loading deployments" />} errorTitle="Deployments unavailable" onRetry={() => void deployments.refetch()}>
                    {deployments.data?.length ? <SectionCard title="Deployment history"><div className="grid gap-3">{deployments.data.map((item) => <SectionCard key={item.id} compact title={item.station_id} titleAs="h3" action={<span className="text-xs capitalize">{item.status}</span>}><div className="flex items-center justify-between text-sm"><span>Recipe {item.recipe_version_id}</span>{item.status === "active" ? <Button type="button" size="sm" variant="outline" onClick={() => crystalApi.rollbackDeployment(item.id).then(() => void deployments.refetch())}>Rollback</Button> : null}</div></SectionCard>)}</div></SectionCard> : projectId ? <EmptyState icon={<Rocket aria-hidden="true" />} title="No deployments" description="Activate a published recipe version on a station." /> : null}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
