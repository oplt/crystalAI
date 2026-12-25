import { useQuery } from "@tanstack/react-query";
import { Cable } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

export default function CrystalIndustrialIntegrationsPage() {
    const integrations = useQuery({
        queryKey: ["crystal", "industrial-integrations"],
        queryFn: ({ signal }) => crystalApi.listIndustrialIntegrations(undefined, signal),
    });
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader title="Industrial integrations" description="Configure independent OPC UA, MQTT and webhook integrations." icon={<Cable aria-hidden="true" />} />
                <QueryBoundary isLoading={integrations.isLoading} isError={integrations.isError} error={integrations.error} errorTitle="Industrial integrations unavailable" onRetry={() => void integrations.refetch()} loadingFallback={<LoadingState label="Loading integrations" />}>
                    {integrations.data?.length ? (
                        <SectionCard title="Configured integrations">
                            {integrations.data.map((item) => <p key={item.id} className="text-sm">{item.name} - {item.protocol} - {item.status}</p>)}
                        </SectionCard>
                    ) : <EmptyState icon={<Cable aria-hidden="true" />} title="No integrations" description="Configure an industrial connection." />}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
