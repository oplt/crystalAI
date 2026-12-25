import { useQuery } from "@tanstack/react-query";
import { Rocket } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

export default function CrystalDeploymentsPage() {
    const deployments = useQuery({
        queryKey: ["crystal", "deployments"],
        queryFn: ({ signal }) => crystalApi.listDeployments(undefined, signal),
    });
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader title="Deployments" description="Activate independent recipe deployments." icon={<Rocket aria-hidden="true" />} />
                <QueryBoundary isLoading={deployments.isLoading} isError={deployments.isError} error={deployments.error} errorTitle="Deployments unavailable" onRetry={() => void deployments.refetch()} loadingFallback={<LoadingState label="Loading deployments" />}>
                    {deployments.data?.length ? (
                        <SectionCard title="Deployment history">
                            {deployments.data.map((item) => <p key={item.id} className="text-sm">{item.station_id} - {item.status}</p>)}
                        </SectionCard>
                    ) : <EmptyState icon={<Rocket aria-hidden="true" />} title="No deployments" description="Activate a published recipe on a station." />}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
