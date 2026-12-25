import { useState } from "react";
import { Link } from "react-router-dom";
import { History, ScanEye } from "lucide-react";
import { EmptyState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { PaginationControls } from "@/components/ui/pagination";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { ROUTES } from "@/lib/routePaths";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { HistoryFilters, HistoryTable } from "../components/HistoryComponents";
import { ProjectScope } from "../components/ProjectScope";
import { useInspectionHistory } from "../hooks/useCrystalInspections";
import { useCrystalProjects } from "../hooks/useCrystalProjects";
import { crystalErrorPresentation } from "../utils";

const PAGE_SIZE = 20;

export default function CrystalHistoryPage() {
    const { overviewQuery, projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const [decision, setDecision] = useState("");
    const [execution, setExecution] = useState("");
    const [offset, setOffset] = useState(0);
    const historyQuery = useInspectionHistory({
        projectId,
        decision,
        status: execution,
        limit: PAGE_SIZE,
        offset,
    });
    const items = historyQuery.data?.items ?? [];
    const total = historyQuery.data?.total ?? 0;
    const overviewError = crystalErrorPresentation(
        overviewQuery.error,
        "Crystal workspace unavailable",
        "Could not load accessible projects.",
    );
    const historyError = crystalErrorPresentation(
        historyQuery.error,
        "Inspection history unavailable",
        "Could not load inspection history.",
    );

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title="Inspection history"
                    description="Filter and review real inspection executions, decisions, and latency."
                    icon={<History aria-hidden="true" />}
                    primaryAction={
                        <Button render={<Link to={ROUTES.crystalInspectionNew} />} nativeButton={false} type="button">
                            <ScanEye data-icon="inline-start" />
                            New inspection
                        </Button>
                    }
                />
                <QueryBoundary
                    isLoading={overviewQuery.isLoading}
                    isError={overviewQuery.isError}
                    error={overviewQuery.error}
                    errorTitle={overviewError.title}
                    errorDescription={overviewError.description}
                    onRetry={() => void overviewQuery.refetch()}
                >
                    {!projects.length ? (
                        <EmptyState
                            icon={<History aria-hidden="true" />}
                            title="No accessible projects"
                            description="Join a project to view its inspection history."
                        />
                    ) : (
                        <SectionCard
                            title="Inspection history"
                            description="Filters are applied by the backend before pagination."
                        >
                            <Stack gap="md">
                                <ProjectScope
                                    projects={projects}
                                    projectId={selectedProjectId}
                                    onProjectChange={(next) => {
                                        setSelectedProjectId(next);
                                        setOffset(0);
                                    }}
                                />
                                <HistoryFilters
                                    decision={decision}
                                    execution={execution}
                                    onDecisionChange={(value) => {
                                        setDecision(value);
                                        setOffset(0);
                                    }}
                                    onExecutionChange={(value) => {
                                        setExecution(value);
                                        setOffset(0);
                                    }}
                                />
                                <QueryBoundary
                                    isLoading={historyQuery.isLoading}
                                    isError={historyQuery.isError}
                                    error={historyQuery.error}
                                    errorTitle={historyError.title}
                                    errorDescription={historyError.description}
                                    onRetry={() => void historyQuery.refetch()}
                                    loadingFallback={
                                        <div className="min-h-32" role="status">
                                            Loading inspection history
                                        </div>
                                    }
                                >
                                    {!items.length ? (
                                        <EmptyState
                                            icon={<History aria-hidden="true" />}
                                            title="No inspections found"
                                            description="Start an inspection or change the filters to see other results."
                                            action={
                                                <Button
                                                    render={<Link to={ROUTES.crystalInspectionNew} />}
                                                    nativeButton={false}
                                                    type="button"
                                                >
                                                    Start an inspection
                                                </Button>
                                            }
                                        />
                                    ) : (
                                        <HistoryTable items={items} />
                                    )}
                                    {total > 0 ? (
                                        <PaginationControls
                                            count={total}
                                            page={Math.floor(offset / PAGE_SIZE)}
                                            rowsPerPage={PAGE_SIZE}
                                            onPageChange={(page) => setOffset(page * PAGE_SIZE)}
                                        />
                                    ) : null}
                                </QueryBoundary>
                            </Stack>
                        </SectionCard>
                    )}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
