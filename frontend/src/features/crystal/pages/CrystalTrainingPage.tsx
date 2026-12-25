import { useQuery } from "@tanstack/react-query";
import { GraduationCap } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

export default function CrystalTrainingPage() {
    const jobs = useQuery({
        queryKey: ["crystal", "training-jobs"],
        queryFn: ({ signal }) => crystalApi.listTrainingJobs(undefined, signal),
    });
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader title="Model training" description="Launch independent model training jobs." icon={<GraduationCap aria-hidden="true" />} />
                <QueryBoundary isLoading={jobs.isLoading} isError={jobs.isError} error={jobs.error} errorTitle="Training jobs unavailable" onRetry={() => void jobs.refetch()} loadingFallback={<LoadingState label="Loading training jobs" />}>
                    {jobs.data?.length ? (
                        <SectionCard title="Training jobs">
                            {jobs.data.map((job) => <p key={job.id} className="text-sm">{job.name} - {job.status}</p>)}
                        </SectionCard>
                    ) : <EmptyState icon={<GraduationCap aria-hidden="true" />} title="No training jobs" description="Start a training job from a published dataset." />}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
