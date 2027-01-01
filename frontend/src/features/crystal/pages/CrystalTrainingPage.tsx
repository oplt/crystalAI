import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { GraduationCap } from "lucide-react";
import { toast } from "@/lib/toast";
import { crystalApi, type CrystalModule } from "@/api/crystal";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { DatasetActionDialog } from "../configuration/DatasetPresentation";
import { ResourceBoundary, UnavailableOperation } from "../configuration/ResourceView";
import { TrainingJobForm } from "../components/TrainingJobForm";
import { TrainingJobList } from "../components/TrainingJobList";
import { TrainingJobDetails } from "../components/TrainingJobDetails";
import { TrainingCapabilities } from "../components/TrainingCapabilities";
import { shouldPollTrainingJob } from "../components/trainingUtils";

function TrainingWorkspace({ module, canWrite }: { module: CrystalModule; canWrite: boolean }) {
    const [params, setParams] = useSearchParams();
    const queryClient = useQueryClient();
    const jobs = useQuery({
        queryKey: queryKeys.crystal.training,
        queryFn: ({ signal }) => crystalApi.listTrainingJobs(signal),
        refetchInterval: (query) =>
            query.state.status !== "error" && query.state.data?.some(shouldPollTrainingJob) ? 3000 : false,
        refetchIntervalInBackground: false,
    });
    const deleteMutation = useMutation({
        mutationFn: (jobId: string) => crystalApi.deleteTrainingJob(jobId),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.training });
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.modelsAll });
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.modelAll });
            toast.success("Training job deleted");
        },
        onError: (error: Error) => {
            toast.error(error.message || "Failed to delete training job");
        },
    });
    const selected = jobs.data?.find((job) => job.id === params.get("job"));
    return (
        <ResourceBoundary query={jobs}>
            {selected ? (
                <TrainingJobDetails key={selected.id} job={selected} canWrite={canWrite} onBack={() => setParams({})} />
            ) : params.has("job") ? (
                <Stack>
                    <PageHeader
                        title="Training job not found"
                        description="This job is unavailable in the current workspace."
                    />
                    <Button variant="outline" onClick={() => setParams({})}>
                        Back to training jobs
                    </Button>
                </Stack>
            ) : (
                <Stack gap="lg">
                    <PageHeader
                        title="Model training"
                        description="Create jobs from published datasets and follow training through to a registered model."
                        icon={<GraduationCap aria-hidden="true" />}
                        primaryAction={
                            canWrite ? (
                                <DatasetActionDialog
                                    title="New training job"
                                    description="Choose a published dataset and a compatible training provider."
                                >
                                    {(close) => (
                                        <TrainingJobForm
                                            trainingModule={module}
                                            onSuccess={(job) => {
                                                close();
                                                setParams({ job: job.id });
                                            }}
                                        />
                                    )}
                                </DatasetActionDialog>
                            ) : undefined
                        }
                    />
                    <TrainingCapabilities module={module} />
                    <TrainingJobList
                        jobs={jobs.data ?? []}
                        onOpen={(id) => setParams({ job: id })}
                        onDelete={
                            canWrite
                                ? (id) => {
                                      if (confirm("Are you sure you want to delete this training job?")) {
                                          deleteMutation.mutate(id);
                                      }
                                  }
                                : undefined
                        }
                    />
                </Stack>
            )}
        </ResourceBoundary>
    );
}

function isTrainingEnabled(module: CrystalModule | undefined) {
    return Boolean(module?.available && module.state !== "disabled");
}

export default function CrystalTrainingPage() {
    const overview = useQuery({
        queryKey: queryKeys.crystal.overview(),
        queryFn: ({ signal }) => crystalApi.overview(signal),
    });
    const module = overview.data?.modules.find((item) => item.key === "training");
    const enabled = isTrainingEnabled(module);
    const canWrite = overview.data?.role === "owner" || overview.data?.role === "editor";
    return (
        <PageShell width="wide">
            <ResourceBoundary query={overview}>
                {enabled && module ? (
                    <TrainingWorkspace module={module} canWrite={canWrite} />
                ) : (
                    <Stack gap="lg">
                        <PageHeader title="Model training" icon={<GraduationCap aria-hidden="true" />} />
                        <UnavailableOperation
                            title="Training disabled"
                            label="Start training"
                            explanation={module?.reason ?? "Training is disabled in this installation."}
                        />
                    </Stack>
                )}
            </ResourceBoundary>
        </PageShell>
    );
}
