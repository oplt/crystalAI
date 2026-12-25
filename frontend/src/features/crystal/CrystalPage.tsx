import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BarChart3, Camera, ClipboardCheck, Database, Factory, GraduationCap, ScanEye, Workflow } from "lucide-react";

import { crystalApi, type CrystalModule } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { StatCard, MetricGrid } from "@/components/Metrics";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { NativeSelect } from "@/components/ui/native-select";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";

const MODULE_LABELS: Record<CrystalModule["key"], string> = {
    stations: "Inspection stations",
    cameras: "Cameras",
    recipes: "Inspection recipes",
    inspections: "Inspections",
    datasets: "Datasets",
    training: "Model training",
    analytics: "Analytics",
};

const MODULE_DESCRIPTIONS: Record<CrystalModule["key"], string> = {
    stations: "Define production-line checkpoints and station context.",
    cameras: "Attach capture sources for vision inspection workflows.",
    recipes: "Configure quality criteria for each product or process.",
    inspections: "Review inspection runs, results and exceptions.",
    datasets: "Organize labeled samples for model evaluation.",
    training: "Manage model versions and training jobs.",
    analytics: "Track yield, defects and quality trends over time.",
};

const MODULE_ICONS: Record<CrystalModule["key"], typeof Factory> = {
    stations: Factory,
    cameras: Camera,
    recipes: Workflow,
    inspections: ClipboardCheck,
    datasets: Database,
    training: GraduationCap,
    analytics: BarChart3,
};

function ModuleCatalog({ modules }: { modules: CrystalModule[] }) {
    return (
        <SectionCard
            title="Inspection modules"
            description="Phase 1 establishes the workspace foundation. Computer vision, cameras, training and industrial integrations arrive in later phases."
        >
            <ResponsiveCardGrid columns={3}>
                {modules.map((module) => {
                    const Icon = MODULE_ICONS[module.key];
                    return (
                        <SectionCard
                            key={module.key}
                            compact
                            variant="subtle"
                            title={MODULE_LABELS[module.key]}
                            titleAs="h3"
                            action={
                                <Badge variant={module.available ? "success" : "outline"}>
                                    {module.available ? "Available" : "Planned"}
                                </Badge>
                            }
                        >
                            <div className="flex items-start gap-2 text-sm text-muted-foreground">
                                <Icon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                                <p>{MODULE_DESCRIPTIONS[module.key]}</p>
                            </div>
                        </SectionCard>
                    );
                })}
            </ResponsiveCardGrid>
        </SectionCard>
    );
}

function CrystalOverviewWorkspace() {
    const [selectedProjectId, setSelectedProjectId] = useState("");
    const overviewQuery = useQuery({
        queryKey: queryKeys.crystal.overview(selectedProjectId || undefined),
        queryFn: ({ signal }) => crystalApi.overview(selectedProjectId || undefined, signal),
        staleTime: QUERY_STALE_TIMES.crystalOverview,
    });
    const overview = overviewQuery.data;

    return (
        <Stack gap="lg">
            <QueryBoundary
                isLoading={overviewQuery.isLoading}
                isError={overviewQuery.isError}
                error={overviewQuery.error}
                errorTitle="Crystal overview unavailable"
                errorFallback="Could not load the Crystal overview."
                onRetry={() => void overviewQuery.refetch()}
                loadingFallback={<LoadingState label="Loading Crystal overview" className="min-h-40" />}
            >
                {overview ? (
                    <>
                        <MetricGrid columns={3}>
                            <StatCard
                                label="Accessible projects"
                                value={overview.accessible_project_count}
                                description="Projects you can scope Crystal to."
                                icon={<Factory aria-hidden="true" className="size-5" />}
                                color="primary"
                            />
                            <StatCard
                                label="Active scope"
                                value={overview.project?.name ?? "All accessible projects"}
                                description="Crystal checks project membership before returning workspace data."
                                icon={<ScanEye aria-hidden="true" className="size-5" />}
                                color="info"
                            />
                            <StatCard
                                label="Available modules"
                                value={`${overview.modules.filter((module) => module.available).length} of ${overview.modules.length}`}
                                description="Phase 1 foundation is ready for later inspection capabilities."
                                icon={<Workflow aria-hidden="true" className="size-5" />}
                                color="secondary"
                            />
                        </MetricGrid>

                        <SectionCard
                            title="Project scope"
                            description="Crystal overview data and future inspections are limited to projects you belong to."
                        >
                            {overview.projects.length ? (
                                <div className="flex max-w-md flex-col gap-1">
                                    <label htmlFor="crystal-project-scope" className="text-sm font-medium">
                                        Project
                                    </label>
                                    <NativeSelect
                                        id="crystal-project-scope"
                                        value={selectedProjectId}
                                        onChange={(event) => setSelectedProjectId(event.target.value)}
                                    >
                                        <option value="">All accessible projects</option>
                                        {overview.projects.map((project) => (
                                            <option key={project.id} value={project.id}>
                                                {project.name}
                                            </option>
                                        ))}
                                    </NativeSelect>
                                </div>
                            ) : (
                                <EmptyState
                                    icon={<Factory aria-hidden="true" />}
                                    title="No projects available"
                                    description="Create or join a project to scope Crystal inspections to your workspace."
                                />
                            )}
                        </SectionCard>

                        <ModuleCatalog modules={overview.modules} />
                    </>
                ) : null}
            </QueryBoundary>
        </Stack>
    );
}

export default function CrystalPage() {
    return (
        <PageShell width="wide">
            <PageHeader
                title="Crystal"
                description="Industrial AI quality inspection overview for your projects."
                icon={<ScanEye aria-hidden="true" />}
                status={<Badge variant="success">Available</Badge>}
            />
            <CrystalOverviewWorkspace />
        </PageShell>
    );
}
