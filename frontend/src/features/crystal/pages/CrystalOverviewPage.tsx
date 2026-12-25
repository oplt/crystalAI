import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ScanEye } from "lucide-react";
import { crystalApi, type CrystalModule, type CrystalInspectionStatus } from "@/api/crystal";
import { EmptyState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { RunStatusBadge } from "@/components/RunStatus";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { ReadOnlyTable, type ReadOnlyTableColumn } from "@/components/ui/ReadOnlyTable";
import { ROUTES } from "@/lib/routePaths";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { InspectionDecisionBadge } from "../components/InspectionResult";
import { InspectionMetrics } from "../components/InspectionMetrics";
import { formatLatency } from "../components/inspectionMetrics";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalProjects } from "../hooks/useCrystalProjects";
import { useAllInspectionHistory } from "../hooks/useCrystalInspections";
import { crystalErrorPresentation } from "../utils";

const moduleLabels: Record<CrystalModule["key"], string> = {
    stations: "Inspection stations",
    cameras: "Cameras",
    recipes: "Inspection recipes",
    inspections: "Inspections",
    datasets: "Datasets",
    training: "Model training",
    analytics: "Analytics",
};

const recentColumns: readonly ReadOnlyTableColumn[] = [
    { key: "id", label: "Inspection" },
    { key: "decision", label: "Decision" },
    { key: "execution", label: "Execution" },
    { key: "latency", label: "Inference" },
    { key: "created", label: "Created" },
    { key: "open", label: "Open" },
];

function ModuleCatalog({ modules }: { modules: readonly CrystalModule[] }) {
    if (!modules.length) return null;
    return (
        <SectionCard title="Workspace modules" description="Crystal capabilities available to your projects.">
            <ResponsiveCardGrid columns={3}>
                {modules.map((module) => (
                    <SectionCard
                        key={module.key}
                        compact
                        variant="subtle"
                        title={moduleLabels[module.key]}
                        titleAs="h3"
                        action={
                            <Badge variant={module.available ? "success" : "outline"}>
                                {module.available ? "Available" : "Planned"}
                            </Badge>
                        }
                    >
                        <p className="text-sm text-muted-foreground">
                            {module.available
                                ? "Ready for use in this workspace."
                                : "Planned for a later workspace phase."}
                        </p>
                    </SectionCard>
                ))}
            </ResponsiveCardGrid>
        </SectionCard>
    );
}

function inspectionPath(inspectionId: string): string {
    return ROUTES.crystalInspection.replace(":inspectionId", encodeURIComponent(inspectionId));
}

export default function CrystalOverviewPage() {
    const { overviewQuery, projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const inspectionsQuery = useAllInspectionHistory(projectId);
    const inspections = inspectionsQuery.data ?? [];
    const readinessQuery = useQuery({
        queryKey: ["crystal", "production-readiness"],
        queryFn: ({ signal }) => crystalApi.productionReadiness(signal),
        staleTime: 30_000,
    });
    const overviewError = crystalErrorPresentation(
        overviewQuery.error,
        "Crystal workspace unavailable",
        "Could not load accessible projects.",
    );
    const inspectionsError = crystalErrorPresentation(
        inspectionsQuery.error,
        "Inspection metrics unavailable",
        "Could not load inspection metrics.",
    );

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title="Crystal overview"
                    description="Monitor real image-inspection activity across your accessible projects."
                    icon={<ScanEye aria-hidden="true" />}
                    status={
                        <Badge variant="secondary">
                            {overviewQuery.data?.accessible_project_count ?? 0} accessible projects
                        </Badge>
                    }
                    primaryAction={
                        <Button render={<Link to={ROUTES.crystalInspectionNew} />} nativeButton={false} type="button">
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
                            icon={<ScanEye aria-hidden="true" />}
                            title="No accessible projects"
                            description="Create or join a project to scope Crystal inspections."
                            action={
                                <Button render={<Link to={ROUTES.projects} />} nativeButton={false} type="button">
                                    Open projects
                                </Button>
                            }
                        />
                    ) : (
                        <>
                            <ProjectScope
                                projects={projects}
                                projectId={selectedProjectId}
                                onProjectChange={setSelectedProjectId}
                            />
                            <QueryBoundary
                                isLoading={inspectionsQuery.isLoading}
                                isError={inspectionsQuery.isError}
                                error={inspectionsQuery.error}
                                errorTitle={inspectionsError.title}
                                errorDescription={inspectionsError.description}
                                onRetry={() => void inspectionsQuery.refetch()}
                            >
                                <InspectionMetrics inspections={inspections} />
                                <SectionCard
                                    title="Recent inspections"
                                    description="The latest real inspection records in this project scope."
                                >
                                    {!inspections.length ? (
                                        <EmptyState
                                            icon={<ScanEye aria-hidden="true" />}
                                            title="No inspections yet"
                                            description="Start an inspection to populate metrics and recent activity."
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
                                        <ReadOnlyTable<CrystalInspectionStatus>
                                            ariaLabel="Recent inspections"
                                            columns={recentColumns}
                                            rows={inspections.slice(0, 5)}
                                            renderCell={(item, column) => {
                                                if (column.key === "id")
                                                    return <span className="font-mono text-xs">{item.id}</span>;
                                                if (column.key === "decision")
                                                    return <InspectionDecisionBadge decision={item.decision} />;
                                                if (column.key === "execution")
                                                    return <RunStatusBadge status={item.status} />;
                                                if (column.key === "latency")
                                                    return formatLatency(item.inference_latency_ms);
                                                if (column.key === "created")
                                                    return new Date(item.created_at).toLocaleString();
                                                return (
                                                    <Button
                                                        type="button"
                                                        variant="outline"
                                                        size="sm"
                                                        render={<Link to={inspectionPath(item.id)} />}
                                                        nativeButton={false}
                                                    >
                                                        Open
                                                    </Button>
                                                );
                                            }}
                                        />
                                    )}
                                </SectionCard>
                            </QueryBoundary>
                            <ModuleCatalog modules={overviewQuery.data?.modules ?? []} />
                            {readinessQuery.data ? (
                                <SectionCard
                                    title="Production readiness"
                                    description="Hardening inventory; hardware and industrial acceptance remain explicitly unvalidated."
                                    action={
                                        <Badge variant={readinessQuery.data.status === "hardened" ? "success" : "warning"}>
                                            {readinessQuery.data.status}
                                        </Badge>
                                    }
                                >
                                    <p className="text-sm text-muted-foreground">
                                        {readinessQuery.data.unvalidated.length
                                            ? `${readinessQuery.data.unvalidated.length} item(s) require target-environment validation.`
                                            : "No known unvalidated readiness items."}
                                    </p>
                                </SectionCard>
                            ) : null}
                        </>
                    )}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
