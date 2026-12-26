import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Camera, CircleAlert, Factory } from "lucide-react";
import { crystalApi, type CrystalCamera } from "@/api/crystal";
import { EmptyState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { ResponsiveCardGrid } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LineChartCard } from "@/components/ui/charts";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { NativeSelect } from "@/components/ui/native-select";
import { ROUTES } from "@/lib/routePaths";
import { formatLatency, summarizeInspections } from "../components/inspectionMetrics";
import { useAllInspectionHistory } from "../hooks/useCrystalInspections";
import { useCrystalCameraPreview } from "../hooks/useCrystalCameras";
import { useObjectUrl } from "../hooks/useObjectUrl";
import { crystalErrorPresentation } from "../utils";

function inspectionPath(inspectionId: string): string {
    return ROUTES.crystalInspection.replace(":inspectionId", encodeURIComponent(inspectionId));
}

function StationPreview({ camera, stationName }: { camera: CrystalCamera; stationName: string }) {
    const previewQuery = useCrystalCameraPreview(camera.id, camera.preview_updated_at);
    const imageUrl = useObjectUrl(previewQuery.data);
    const live = camera.status === "active";
    return (
        <Card className="overflow-hidden">
            <CardHeader className="flex-row items-center justify-between">
                <CardTitle as="h3" className="text-base">
                    {stationName}
                </CardTitle>
                <span
                    className={`inline-flex items-center gap-1.5 text-xs font-medium ${live ? "text-success-deep" : "text-muted-foreground"}`}
                >
                    <span className={`size-2 rounded-full ${live ? "bg-success" : "bg-muted-foreground"}`} />
                    {live ? "Live" : camera.status}
                </span>
            </CardHeader>
            <CardContent className="pt-0">
                <div className="grid aspect-[16/9] overflow-hidden rounded-sm border border-border bg-muted">
                    {imageUrl ? (
                        <img src={imageUrl} alt={`${camera.name} live preview`} className="size-full object-cover" />
                    ) : (
                        <div className="grid place-items-center text-muted-foreground">
                            <Camera aria-hidden="true" className="size-8" />
                        </div>
                    )}
                </div>
                <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground">
                    <span>{camera.name}</span>
                    <span>{camera.source_type.toUpperCase()}</span>
                </div>
            </CardContent>
        </Card>
    );
}

export default function CrystalOverviewPage() {
    const overviewQuery = useQuery({
        queryKey: ["crystal", "overview"],
        queryFn: ({ signal }) => crystalApi.overview(undefined, signal),
    });
    const stationsQuery = useQuery({
        queryKey: ["crystal", "stations"],
        queryFn: ({ signal }) => crystalApi.listStations(undefined, signal),
    });
    const camerasQuery = useQuery({
        queryKey: ["crystal", "cameras"],
        queryFn: ({ signal }) => crystalApi.listCameras(undefined, signal),
    });
    const inspectionsQuery = useAllInspectionHistory();
    const inspections = inspectionsQuery.data ?? [];
    const readinessQuery = useQuery({
        queryKey: ["crystal", "production-readiness"],
        queryFn: ({ signal }) => crystalApi.productionReadiness(signal),
        staleTime: 30_000,
    });
    const overviewError = crystalErrorPresentation(
        overviewQuery.error,
        "Crystal workspace unavailable",
        "Could not load the Crystal workspace.",
    );
    const summary = summarizeInspections(inspections);
    const passRate = summary.total ? (summary.passed / summary.total) * 100 : null;
    const defects = summary.failed + summary.review + summary.errors;
    const chartData = [...inspections]
        .reverse()
        .slice(-8)
        .map((inspection) => ({
            time: new Date(inspection.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
            yield: inspection.decision === "PASS" ? 100 : inspection.decision === "FAIL" ? 20 : 55,
        }));
    const recentDefects = inspections.filter((inspection) => inspection.decision !== "PASS").slice(0, 5);
    const stations = stationsQuery.data ?? [];
    const cameras = camerasQuery.data ?? [];
    const cameraStations = stations.length
        ? stations.slice(0, 2).map((station) => ({
              station,
              camera: cameras.find((camera) => camera.station_id === station.id),
          }))
        : cameras.slice(0, 2).map((camera) => ({
              station: null,
              camera,
          }));

    return (
        <PageShell width="wide">
            <Stack gap="md">
                <PageHeader
                    title="Operations overview"
                    description="Production / Overview"
                    icon={<Factory aria-hidden="true" />}
                    primaryAction={
                        <Button render={<Link to={ROUTES.crystalInspectionNew} />} nativeButton={false} type="button">
                            New inspection
                        </Button>
                    }
                />
                <QueryBoundary
                    isLoading={
                        overviewQuery.isLoading ||
                        stationsQuery.isLoading ||
                        camerasQuery.isLoading ||
                        inspectionsQuery.isLoading
                    }
                    isError={
                        overviewQuery.isError ||
                        stationsQuery.isError ||
                        camerasQuery.isError ||
                        inspectionsQuery.isError
                    }
                    error={overviewQuery.error ?? stationsQuery.error ?? camerasQuery.error ?? inspectionsQuery.error}
                    errorTitle={overviewError.title}
                    errorDescription={overviewError.description}
                    onRetry={() => void overviewQuery.refetch()}
                >
                    <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                            {readinessQuery.data ? (
                                <Badge variant={readinessQuery.data.status === "hardened" ? "success" : "warning"}>
                                    {readinessQuery.data.status}
                                </Badge>
                            ) : null}
                        </div>
                        <NativeSelect aria-label="Dashboard period" className="h-9 w-28" defaultValue="today">
                            <option value="today">Today</option>
                            <option value="week">This week</option>
                            <option value="month">This month</option>
                        </NativeSelect>
                    </div>

                    <ResponsiveCardGrid columns={4}>
                        {[
                            ["Inspections", summary.total.toLocaleString(), "Inspections"],
                            ["Pass rate", passRate == null ? "—" : `${passRate.toFixed(1)}%`, "Pass rate"],
                            ["Defects", defects.toLocaleString(), "Defects"],
                            ["Latency", formatLatency(summary.averageInferenceMs), "Latency"],
                        ].map(([label, value, key]) => (
                            <Card key={key} className="min-h-28">
                                <CardContent className="py-5">
                                    <p className="text-sm text-muted-foreground">{label}</p>
                                    <p className="mt-2 text-2xl/8 font-semibold tracking-[-0.48px] [font-variant-numeric:tabular-nums]">
                                        {value}
                                    </p>
                                </CardContent>
                            </Card>
                        ))}
                    </ResponsiveCardGrid>

                    {cameraStations.length ? (
                        <ResponsiveCardGrid columns={2}>
                            {cameraStations.map(({ station, camera }) =>
                                camera ? (
                                    <StationPreview
                                        key={camera.id}
                                        camera={camera}
                                        stationName={station?.name ?? camera.name}
                                    />
                                ) : (
                                    <Card key={station?.id}>
                                        <CardHeader className="flex-row items-center justify-between">
                                            <CardTitle as="h3" className="text-base">
                                                {station?.name}
                                            </CardTitle>
                                            <Badge variant="outline">{station?.status}</Badge>
                                        </CardHeader>
                                        <CardContent>
                                            <div className="grid aspect-[16/9] place-items-center rounded-sm border border-border bg-muted text-muted-foreground">
                                                <Camera aria-hidden="true" className="size-8" />
                                            </div>
                                        </CardContent>
                                    </Card>
                                ),
                            )}
                        </ResponsiveCardGrid>
                    ) : (
                        <Card>
                            <CardContent className="py-8">
                                <EmptyState
                                    icon={<Factory aria-hidden="true" />}
                                    title="No stations configured"
                                    description="Add an inspection station and camera to populate the live operations view."
                                    action={
                                        <Button render={<Link to={ROUTES.crystalStations} />} nativeButton={false}>
                                            Configure stations
                                        </Button>
                                    }
                                />
                            </CardContent>
                        </Card>
                    )}

                    <LineChartCard
                        title="Production yield"
                        description="Last 8 inspection results"
                        data={chartData}
                        xKey="time"
                        series={[{ dataKey: "yield", label: "Yield", color: "var(--success)" }]}
                        height={220}
                        className="min-w-0"
                    />

                    <Card>
                        <CardHeader className="flex-row items-center justify-between">
                            <CardTitle as="h3">Recent defects</CardTitle>
                            <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                render={<Link to={ROUTES.crystalHistory} />}
                                nativeButton={false}
                            >
                                View history
                            </Button>
                        </CardHeader>
                        <CardContent>
                            {recentDefects.length ? (
                                <div className="divide-y divide-border">
                                    {recentDefects.map((inspection) => (
                                        <Link
                                            key={inspection.id}
                                            to={inspectionPath(inspection.id)}
                                            className="flex items-center gap-3 py-3 text-sm hover:text-link-text"
                                        >
                                            <CircleAlert
                                                aria-hidden="true"
                                                className="size-4 shrink-0 text-destructive-deep"
                                            />
                                            <span className="min-w-0 flex-1 truncate">
                                                {inspection.decision === "FAIL"
                                                    ? "Inspection failed"
                                                    : inspection.decision === "REVIEW"
                                                      ? "Manual review"
                                                      : "Processing error"}
                                            </span>
                                            <span className="shrink-0 text-muted-foreground">
                                                {new Date(inspection.created_at).toLocaleTimeString([], {
                                                    hour: "2-digit",
                                                    minute: "2-digit",
                                                    second: "2-digit",
                                                })}
                                            </span>
                                        </Link>
                                    ))}
                                </div>
                            ) : (
                                <p className="py-4 text-sm text-muted-foreground">No defects have been recorded.</p>
                            )}
                        </CardContent>
                    </Card>
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
