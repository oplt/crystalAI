import { useQuery } from "@tanstack/react-query";
import { Factory } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

export default function CrystalStationsPage() {
    const stations = useQuery({
        queryKey: ["crystal", "stations"],
        queryFn: ({ signal }) => crystalApi.listStations(undefined, signal),
    });
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader title="Inspection stations" description="Manage independent production checkpoints." icon={<Factory aria-hidden="true" />} />
                <QueryBoundary isLoading={stations.isLoading} isError={stations.isError} error={stations.error} errorTitle="Stations unavailable" onRetry={() => void stations.refetch()} loadingFallback={<LoadingState label="Loading stations" />}>
                    {stations.data?.length ? (
                        <SectionCard title="Configured stations">
                            {stations.data.map((station) => <p key={station.id} className="text-sm">{station.name} - {station.status}</p>)}
                        </SectionCard>
                    ) : <EmptyState icon={<Factory aria-hidden="true" />} title="No stations" description="Create a station to begin." />}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
