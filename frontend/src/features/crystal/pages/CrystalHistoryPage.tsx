import { useState } from "react";
import { Link } from "react-router-dom";
import { History, ScanEye } from "lucide-react";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { ROUTES } from "@/lib/routePaths";
import { HistoryTable } from "../components/HistoryComponents";
import { useInspectionHistory } from "../hooks/useCrystalInspections";

const HISTORY_PAGE_SIZE = 50;

export default function CrystalHistoryPage() {
    const [cursorStack, setCursorStack] = useState<string[]>([]);
    const cursor = cursorStack.at(-1);
    const offset = cursorStack.length * HISTORY_PAGE_SIZE;
    const historyQuery = useInspectionHistory({ limit: HISTORY_PAGE_SIZE, offset, cursor });
    const items = historyQuery.data?.items ?? [];
    const total = historyQuery.data?.total ?? 0;
    const nextCursor = historyQuery.data?.next_cursor ?? null;
    const hasPrevious = cursorStack.length > 0;
    const hasNext = Boolean(nextCursor);
    return (
        <PageShell width="wide">
            <Stack gap="lg">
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
                    <SectionCard
                        descriptionAsTooltip
                        title="Inspection history"
                        description="Persisted operational inspection records."
                    >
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
                                            onClick={() => setCursorStack((prev) => prev.slice(0, -1))}
                                        >
                                            Previous
                                        </Button>
                                        <Button
                                            type="button"
                                            variant="outline"
                                            size="sm"
                                            disabled={!hasNext || historyQuery.isFetching}
                                            onClick={() => {
                                                if (nextCursor) setCursorStack((prev) => [...prev, nextCursor]);
                                            }}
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
