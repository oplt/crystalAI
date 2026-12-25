import { useQuery } from "@tanstack/react-query";
import { Database } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

export default function CrystalDatasetsPage() {
    const datasets = useQuery({
        queryKey: ["crystal", "datasets"],
        queryFn: ({ signal }) => crystalApi.listDatasets(undefined, signal),
    });
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader title="Datasets" description="Manage independent inspection datasets." icon={<Database aria-hidden="true" />} />
                <QueryBoundary isLoading={datasets.isLoading} isError={datasets.isError} error={datasets.error} errorTitle="Datasets unavailable" onRetry={() => void datasets.refetch()} loadingFallback={<LoadingState label="Loading datasets" />}>
                    {datasets.data?.length ? (
                        <SectionCard title="Dataset catalog">
                            {datasets.data.map((dataset) => <p key={dataset.id} className="text-sm">{dataset.name}</p>)}
                        </SectionCard>
                    ) : <EmptyState icon={<Database aria-hidden="true" />} title="No datasets" description="Create an inspection dataset." />}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
