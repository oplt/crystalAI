import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Factory } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { Textarea } from "@/components/ui/textarea";
import { queryKeys } from "@/lib/queryKeys";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalProjects } from "../hooks/useCrystalProjects";

export default function CrystalStationsPage() {
    const { projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const queryClient = useQueryClient();
    const [name, setName] = useState("");
    const [location, setLocation] = useState("");
    const [description, setDescription] = useState("");
    const stationsQuery = useQuery({
        queryKey: queryKeys.crystal.overview(projectId),
        queryFn: ({ signal }) => crystalApi.listStations(projectId || undefined, signal),
        enabled: Boolean(projectId),
    });
    const mutation = useMutation({
        mutationFn: () => crystalApi.createStation({ project_id: projectId, name, location: location || null, description: description || null, status: "active", config: {} }),
        onSuccess: async () => {
            setName(""); setLocation(""); setDescription("");
            await queryClient.invalidateQueries({ queryKey: queryKeys.crystal.overview(projectId) });
        },
    });
    function submit(event: FormEvent) {
        event.preventDefault();
        if (projectId && name.trim()) mutation.mutate();
    }
    return (
        <PageShell width="wide">
            <PageHeader title="Inspection stations" description="Define production-line checkpoints and station context." icon={<Factory aria-hidden="true" />} />
            <CrystalWorkspaceNav />
            <Stack gap="lg">
                <ProjectScope projects={projects} projectId={selectedProjectId} onProjectChange={setSelectedProjectId} />
                {projectId ? (
                    <SectionCard title="Station configuration" description="Create a project-scoped inspection station.">
                        <form className="grid gap-4 md:grid-cols-2" onSubmit={submit}>
                            <Field><FieldLabel htmlFor="station-name">Name</FieldLabel><Input id="station-name" value={name} onChange={(e) => setName(e.target.value)} required /></Field>
                            <Field><FieldLabel htmlFor="station-location">Location</FieldLabel><Input id="station-location" value={location} onChange={(e) => setLocation(e.target.value)} /></Field>
                            <Field className="md:col-span-2"><FieldLabel htmlFor="station-description">Description</FieldLabel><Textarea id="station-description" value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
                            <Button type="submit" disabled={!name.trim() || mutation.isPending}>Create station</Button>
                        </form>
                    </SectionCard>
                ) : null}
                <QueryBoundary isLoading={stationsQuery.isLoading} isError={stationsQuery.isError} error={stationsQuery.error} loadingFallback={<LoadingState label="Loading stations" />} errorTitle="Stations unavailable" onRetry={() => void stationsQuery.refetch()}>
                    {stationsQuery.data?.length ? (
                        <SectionCard title="Configured stations">
                            <div className="grid gap-3 md:grid-cols-2">{stationsQuery.data.map((station) => (
                                <SectionCard key={station.id} compact title={station.name} titleAs="h3" action={<span className="text-xs capitalize">{station.status}</span>}>
                                    <p className="text-sm text-muted-foreground">{station.location || "No location"}{station.description ? ` — ${station.description}` : ""}</p>
                                </SectionCard>
                            ))}</div>
                        </SectionCard>
                    ) : projectId ? <EmptyState icon={<Factory aria-hidden="true" />} title="No stations configured" description="Create the first inspection station for this project." /> : null}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
