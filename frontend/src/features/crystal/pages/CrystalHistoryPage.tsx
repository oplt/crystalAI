import { useState } from "react";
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
import { useInspectionHistory } from "../hooks/useCrystalInspections";

const HISTORY_PAGE_SIZE = 50;

export default function CrystalHistoryPage() {
    const [offset, setOffset] = useState(0);
    const historyQuery = useInspectionHistory({ limit: HISTORY_PAGE_SIZE, offset });
    const items = historyQuery.data?.items ?? [];
    const total = historyQuery.data?.total ?? 0;
    const hasPrevious = offset > 0;
    const hasNext = offset + items.length < total;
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
                            <EmptyState
                                icon={<History aria-hidden="true" />}
                                title="No inspections found"
                                description="Start an inspection to populate history."
                            />
                        ) : (
                            <Stack gap="md">
                                <HistoryTable items={items} />
                                <div className="flex items-center justify-between text-xs text-muted-foreground">
                                    <span>
                                        Showing {offset + 1}–{offset + items.length} of {total.toLocaleString()}
                                    </span>
                                    <div className="flex items-center gap-2">
                                        <Button
                                            type="button"
                                            variant="outline"
                                            size="sm"
                                            disabled={!hasPrevious || historyQuery.isFetching}
                                            onClick={() => setOffset((prev) => Math.max(0, prev - HISTORY_PAGE_SIZE))}
                                        >
                                            Previous
                                        </Button>
                                        <Button
                                            type="button"
                                            variant="outline"
                                            size="sm"
                                            disabled={!hasNext || historyQuery.isFetching}
                                            onClick={() => setOffset((prev) => prev + HISTORY_PAGE_SIZE)}
                                        >
                                            Next
                                        </Button>
                                    </div>
                                </div>
                            </Stack>
                        )}
                    </SectionCard>
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
