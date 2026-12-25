import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { GraduationCap } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalProjects } from "../hooks/useCrystalProjects";

export default function CrystalTrainingPage() {
    const { projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const [name, setName] = useState("Custom defect model");
    const [datasetVersionId, setDatasetVersionId] = useState("");
    const [provider, setProvider] = useState<"local" | "external">("local");
    const jobs = useQuery({
        queryKey: ["crystal", "training-jobs", projectId],
        queryFn: ({ signal }) => crystalApi.listTrainingJobs(projectId || undefined, signal),
        enabled: Boolean(projectId),
        refetchInterval: (query) => query.state.data?.some((job) => job.status === "queued" || job.status === "running") ? 3000 : false,
    });
    const datasets = useQuery({
        queryKey: ["crystal", "datasets", projectId],
        queryFn: ({ signal }) => crystalApi.listDatasets(projectId || undefined, signal),
        enabled: Boolean(projectId),
    });
    const createJob = useMutation({
        mutationFn: () => crystalApi.createTrainingJob({ project_id: projectId, dataset_version_id: datasetVersionId, name, provider, epochs: 50, batch_size: 16, image_size: 640, learning_rate: 0.001, seed: 42 }),
        onSuccess: () => void jobs.refetch(),
    });
    return (
        <PageShell width="wide">
            <PageHeader title="Model training" description="Launch reproducible training jobs and export portable experiment packages." icon={<GraduationCap aria-hidden="true" />} />
            <CrystalWorkspaceNav />
            <Stack gap="lg">
                <ProjectScope projects={projects} projectId={selectedProjectId} onProjectChange={setSelectedProjectId} />
                {projectId ? (
                    <SectionCard title="Training configuration">
                        <div className="grid gap-4 md:grid-cols-2">
                            <Field><FieldLabel htmlFor="training-name">Job name</FieldLabel><Input id="training-name" value={name} onChange={(e) => setName(e.target.value)} /></Field>
                            <Field><FieldLabel htmlFor="dataset-version-id">Published dataset version ID</FieldLabel><Input id="dataset-version-id" value={datasetVersionId} onChange={(e) => setDatasetVersionId(e.target.value)} placeholder="Paste immutable version ID" /></Field>
                            <Field><FieldLabel htmlFor="training-provider">Provider</FieldLabel><NativeSelect id="training-provider" value={provider} onChange={(e) => setProvider(e.target.value as "local" | "external")}><option value="local">Local CPU/GPU</option><option value="external">External export (Kaggle / Colab)</option></NativeSelect></Field>
                            <Button type="button" disabled={!datasetVersionId.trim() || createJob.isPending} onClick={() => createJob.mutate()}>Start training</Button>
                        </div>
                        {datasets.data?.length ? null : <p className="mt-3 text-sm text-muted-foreground">Create and publish a dataset version before starting training.</p>}
                    </SectionCard>
                ) : null}
                <QueryBoundary isLoading={jobs.isLoading} isError={jobs.isError} error={jobs.error} loadingFallback={<LoadingState label="Loading training jobs" />} errorTitle="Training jobs unavailable" onRetry={() => void jobs.refetch()}>
                    {jobs.data?.length ? (
                        <SectionCard title="Training jobs">
                            <div className="grid gap-3">{jobs.data.map((job) => (
                                <SectionCard key={job.id} compact title={job.name} titleAs="h3" action={<span className="text-xs capitalize">{job.status}</span>}>
                                    <p className="text-sm text-muted-foreground">Provider: {job.provider} · Progress: {job.progress}% · Epoch: {job.current_epoch}/{job.total_epochs}</p>
                                    {job.status === "completed" ? <p className="mt-2 text-sm">Portable export prepared. Import resulting ONNX through Model Registry and approve it before deployment.</p> : null}
                                    {(job.status === "queued" || job.status === "running") ? <Button type="button" size="sm" variant="outline" className="mt-3" onClick={() => crystalApi.cancelTrainingJob(job.id).then(() => void jobs.refetch())}>Cancel</Button> : null}
                                </SectionCard>
                            ))}</div>
                        </SectionCard>
                    ) : projectId ? <EmptyState icon={<GraduationCap aria-hidden="true" />} title="No training jobs" description="Start a training job from a published dataset version." /> : null}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
