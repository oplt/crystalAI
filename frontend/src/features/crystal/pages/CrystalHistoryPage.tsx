import { Link } from "react-router-dom";
import { History, ScanEye } from "lucide-react";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { ROUTES } from "@/lib/routePaths";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { HistoryTable } from "../components/HistoryComponents";
import { useAllInspectionHistory } from "../hooks/useCrystalInspections";

export default function CrystalHistoryPage() {
    const historyQuery = useAllInspectionHistory();
    const items = historyQuery.data ?? [];
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title="Inspection history"
                    description="Review independent inspection executions and results."
                    icon={<History aria-hidden="true" />}
                    primaryAction={
                        <Button render={<Link to={ROUTES.crystalInspectionNew} />} nativeButton={false} type="button">
                            <ScanEye data-icon="inline-start" />
                            New inspection
                        </Button>
                    }
                />
                <QueryBoundary
                    isLoading={historyQuery.isLoading}
                    isError={historyQuery.isError}
                    error={historyQuery.error}
                    errorTitle="Inspection history unavailable"
                    onRetry={() => void historyQuery.refetch()}
                    loadingFallback={<LoadingState label="Loading inspection history" />}
                >
                    <SectionCard title="Inspection history" description="Persisted operational inspection records.">
                        {!items.length ? (
                            <EmptyState icon={<History aria-hidden="true" />} title="No inspections found" description="Start an inspection to populate history." />
                        ) : (
                            <HistoryTable items={items} />
                        )}
                    </SectionCard>
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
