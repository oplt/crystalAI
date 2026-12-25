import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalProjects } from "../hooks/useCrystalProjects";

export default function CrystalDatasetsPage() {
    const { projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const [name, setName] = useState("");
    const [description, setDescription] = useState("");
    const [datasetId, setDatasetId] = useState("");
    const [className, setClassName] = useState("");
    const [classId, setClassId] = useState("0");
    const queryClient = useQueryClient();
    const datasets = useQuery({
        queryKey: ["crystal", "datasets", projectId],
        queryFn: ({ signal }) => crystalApi.listDatasets(projectId || undefined, signal),
        enabled: Boolean(projectId),
    });
    const classes = useQuery({
        queryKey: ["crystal", "dataset-classes", datasetId],
        queryFn: ({ signal }) => crystalApi.listDatasetClasses(datasetId, signal),
        enabled: Boolean(datasetId),
    });
    const versions = useQuery({
        queryKey: ["crystal", "dataset-versions", datasetId],
        queryFn: ({ signal }) => crystalApi.listDatasetVersions(datasetId, signal),
        enabled: Boolean(datasetId),
    });
    const createDataset = useMutation({
        mutationFn: () => crystalApi.createDataset({ project_id: projectId, name, description: description || null }),
        onSuccess: async (dataset) => {
            setDatasetId(dataset.id);
            setName("");
            setDescription("");
            await queryClient.invalidateQueries({ queryKey: ["crystal", "datasets", projectId] });
        },
    });
    const createClass = useMutation({
        mutationFn: () => crystalApi.createDatasetClass(datasetId, { class_id: Number(classId), name: className }),
        onSuccess: async () => {
            setClassName("");
            await queryClient.invalidateQueries({ queryKey: ["crystal", "dataset-classes", datasetId] });
        },
    });
    const createVersion = useMutation({
        mutationFn: () => crystalApi.createDatasetVersion(datasetId, { version: "1.0.0", train_ratio: 0.70, validation_ratio: 0.15, test_ratio: 0.15, seed: 42 }),
        onSuccess: async () => queryClient.invalidateQueries({ queryKey: ["crystal", "dataset-versions", datasetId] }),
    });
    function submit(event: FormEvent) {
        event.preventDefault();
        if (projectId && name.trim()) createDataset.mutate();
    }
    return (
        <PageShell width="wide">
            <PageHeader title="Datasets" description="Define defect classes, validate YOLO annotations and publish reproducible splits." icon={<Database aria-hidden="true" />} />
            <CrystalWorkspaceNav />
            <Stack gap="lg">
                <ProjectScope projects={projects} projectId={selectedProjectId} onProjectChange={setSelectedProjectId} />
                {projectId ? (
                    <SectionCard title="Create dataset">
                        <form className="grid gap-4 md:grid-cols-2" onSubmit={submit}>
                            <Field><FieldLabel htmlFor="dataset-name">Name</FieldLabel><Input id="dataset-name" value={name} onChange={(e) => setName(e.target.value)} required /></Field>
                            <Field><FieldLabel htmlFor="dataset-description">Description</FieldLabel><Textarea id="dataset-description" value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
                            <Button type="submit" disabled={!name.trim() || createDataset.isPending}>Create dataset</Button>
                        </form>
                    </SectionCard>
                ) : null}
                <QueryBoundary isLoading={datasets.isLoading} isError={datasets.isError} error={datasets.error} loadingFallback={<LoadingState label="Loading datasets" />} errorTitle="Datasets unavailable" onRetry={() => void datasets.refetch()}>
                    {datasets.data?.length ? (
                        <SectionCard title="Dataset catalog">
                            <div className="grid gap-3 md:grid-cols-2">{datasets.data.map((dataset) => (
                                <SectionCard key={dataset.id} compact title={dataset.name} titleAs="h3" action={<Button type="button" size="sm" variant="outline" onClick={() => setDatasetId(dataset.id)}>Configure</Button>}>
                                    <p className="text-sm text-muted-foreground">{dataset.description || "No description"}</p>
                                </SectionCard>
                            ))}</div>
                        </SectionCard>
                    ) : projectId ? <EmptyState icon={<Database aria-hidden="true" />} title="No datasets" description="Create a dataset before importing images and annotations." /> : null}
                </QueryBoundary>
                {datasetId ? (
                    <SectionCard title="Classes and immutable version">
                        <div className="grid gap-4 md:grid-cols-2">
                            <Field><FieldLabel htmlFor="class-id">Class ID</FieldLabel><Input id="class-id" type="number" min="0" value={classId} onChange={(e) => setClassId(e.target.value)} /></Field>
                            <Field><FieldLabel htmlFor="class-name">Defect class</FieldLabel><Input id="class-name" value={className} onChange={(e) => setClassName(e.target.value)} /></Field>
                            <Button type="button" disabled={!className.trim() || createClass.isPending} onClick={() => createClass.mutate()}>Add class</Button>
                            <Button type="button" variant="outline" disabled={createVersion.isPending} onClick={() => createVersion.mutate()}>Create version 1.0.0</Button>
                        </div>
                        <p className="mt-4 text-sm text-muted-foreground">Classes: {classes.data?.map((item) => `${item.class_id}:${item.name}`).join(", ") || "None"}</p>
                        {versions.data?.length ? <p className="mt-2 text-sm">Versions: {versions.data.map((item) => `${item.version} (${item.status}, train ${item.train_count})`).join("; ")}</p> : null}
                    </SectionCard>
                ) : null}
            </Stack>
        </PageShell>
    );
}
