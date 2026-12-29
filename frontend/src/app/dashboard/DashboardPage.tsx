import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Camera, CircleAlert, Factory } from "lucide-react";
import {
    crystalApi,
    type CrystalCamera,
    type CrystalInspectionAnalyticsSummary,
    type CrystalInspectionStatus,
    type CrystalStation,
} from "@/api/crystal";
import { EmptyState } from "@/components/Feedback";
import { PageShell, Stack } from "@/components/PageLayout";
import { ResponsiveCardGrid } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LineChartCard } from "@/components/ui/charts";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { NativeSelect } from "@/components/ui/native-select";
import { ROUTES } from "@/lib/routePaths";
import { formatLatency } from "@/features/crystal/components/inspectionMetrics";
import { useCrystalAnalytics, type AnalyticsPeriod } from "@/features/crystal/hooks/useCrystalAnalytics";
import { useCrystalCameraPreview, useCrystalCameras } from "@/features/crystal/hooks/useCrystalCameras";
import { useCrystalCameraStream } from "@/features/crystal/hooks/useCrystalCameraStream";
import { useObjectUrl } from "@/features/crystal/hooks/useObjectUrl";
import { crystalErrorPresentation } from "@/features/crystal/utils";

const ZERO_COUNTS = { total: 0, completed: 0, passed: 0, failed: 0, review: 0, error: 0, pending: 0 };

function inspectionPath(inspectionId: string): string {
    return ROUTES.crystalInspection.replace(":inspectionId", encodeURIComponent(inspectionId));
}

function buildChartData(analytics: CrystalInspectionAnalyticsSummary | undefined, period: AnalyticsPeriod) {
    return (analytics?.series ?? [])
        .filter((bucket) => bucket.operational_yield_pct !== null)
        .map((bucket) => ({
            time: new Date(bucket.bucket_start).toLocaleString(
                [],
                period === "today" ? { hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric" },
            ),
            yield: Number((bucket.operational_yield_pct ?? 0).toFixed(1)),
        }));
}

function shouldLoadPreviewFallback(cameraEnabled: boolean, streamLoading: boolean): boolean {
    return !cameraEnabled || streamLoading;
}

function stationPreviewStatus(
    stream: { frame?: Blob; error?: unknown; isLoading: boolean },
    cameraStatus: string,
): { live: boolean; label: string } {
    const live = Boolean(stream.frame) && !stream.error && !stream.isLoading;
    const status = stream.error ? "offline" : stream.isLoading ? "connecting" : cameraStatus;
    return { live, label: live ? "Live" : status };
}

function StationPreview({ camera, stationName }: { camera: CrystalCamera; stationName: string }) {
    const enabled = camera.status !== "inactive";
    const sourceKey = `${camera.source_type}:${JSON.stringify(camera.source_config_json)}`;
    const stream = useCrystalCameraStream(camera.id, enabled, sourceKey);
    const previewQuery = useCrystalCameraPreview(
        camera.id,
        camera.preview_updated_at,
        shouldLoadPreviewFallback(enabled, stream.isLoading),
    );
    const imageUrl = useObjectUrl(stream.frame ?? previewQuery.data);
    const { live, label } = stationPreviewStatus(stream, camera.status);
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
                    {label}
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

function StationSection({ stations, cameras }: { stations: CrystalStation[]; cameras: CrystalCamera[] }) {
    const cameraStations = stations.length
        ? stations.slice(0, 2).map((station) => ({
              station,
              camera: cameras.find((camera) => camera.station_id === station.id),
          }))
        : cameras.slice(0, 2).map((camera) => ({ station: null, camera }));
    if (!cameraStations.length) {
        return (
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
        );
    }
    return (
        <ResponsiveCardGrid columns={2}>
            {cameraStations.map(({ station, camera }) =>
                camera ? (
                    <StationPreview key={camera.id} camera={camera} stationName={station?.name ?? camera.name} />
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
    );
}

function attentionLabel(decision: CrystalInspectionStatus["decision"]): string {
    if (decision === "FAIL") return "Rejected (FAIL)";
    if (decision === "REVIEW") return "Manual review";
    return "Processing error";
}

function RecentAttention({ inspections }: { inspections: CrystalInspectionStatus[] }) {
    return (
        <Card>
            <CardHeader className="flex-row items-center justify-between">
                <CardTitle as="h3">Recent completed exceptions</CardTitle>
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
                {inspections.length ? (
                    <div className="divide-y divide-border">
                        {inspections.map((inspection) => (
                            <Link
                                key={inspection.id}
                                to={inspectionPath(inspection.id)}
                                className="flex items-center gap-3 py-3 text-sm hover:text-link-text"
                            >
                                <CircleAlert aria-hidden="true" className="size-4 shrink-0 text-destructive-deep" />
                                <span className="min-w-0 flex-1 truncate">{attentionLabel(inspection.decision)}</span>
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
                    <p className="py-4 text-sm text-muted-foreground">
                        No completed failures, reviews, or errors in this window.
                    </p>
                )}
            </CardContent>
        </Card>
    );
}

function AnalyticsKpiGrid({ analytics }: { analytics: CrystalInspectionAnalyticsSummary | undefined }) {
    const counts = analytics?.counts ?? ZERO_COUNTS;
    const yieldPct = analytics?.operational_yield_pct ?? null;
    const cards = [
        ["Inspections", counts.total.toLocaleString()],
        ["Operational yield", yieldPct == null ? "—" : `${yieldPct.toFixed(1)}%`],
        ["Rejected (FAIL)", counts.failed.toLocaleString()],
        ["Latency", formatLatency(analytics?.average_inference_ms)],
    ] as const;
    return (
        <div className="grid w-full min-w-0 grid-cols-1 items-stretch gap-[var(--layout-gap,0.75rem)] @min-[640px]/page-content:grid-cols-4">
            {cards.map(([label, value]) => (
                <Card key={label} className="min-h-28">
                    <CardContent className="py-5">
                        <p className="text-sm text-muted-foreground">{label}</p>
                        <p className="mt-2 text-2xl/8 font-semibold tracking-[-0.48px] [font-variant-numeric:tabular-nums]">
                            {value}
                        </p>
                    </CardContent>
                </Card>
            ))}
        </div>
    );
}

function OverviewToolbar(props: {
    readinessStatus: string | undefined;
    counts: typeof ZERO_COUNTS;
    stationId: string;
    stations: CrystalStation[];
    period: AnalyticsPeriod;
    onStationChange: (value: string) => void;
    onPeriodChange: (value: AnalyticsPeriod) => void;
}) {
    const { readinessStatus, counts, stationId, stations, period, onStationChange, onPeriodChange } = props;
    return (
        <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
                {readinessStatus ? (
                    <Badge variant={readinessStatus === "hardened" ? "success" : "warning"}>{readinessStatus}</Badge>
                ) : null}
                <span className="text-xs text-muted-foreground">
                    Excluded: {counts.review.toLocaleString()} review · {counts.error.toLocaleString()} error ·{" "}
                    {counts.pending.toLocaleString()} pending
                </span>
            </div>
            <div className="flex items-center gap-2">
                <NativeSelect
                    aria-label="Station filter"
                    className="h-9 w-40"
                    value={stationId}
                    onChange={(event) => onStationChange(event.target.value)}
                >
                    <option value="">All stations</option>
                    {stations.map((station) => (
                        <option key={station.id} value={station.id}>
                            {station.name}
                        </option>
                    ))}
                </NativeSelect>
                <NativeSelect
                    aria-label="Dashboard period"
                    className="h-9 w-32"
                    value={period}
                    onChange={(event) => onPeriodChange(event.target.value as AnalyticsPeriod)}
                >
                    <option value="today">Last 24h</option>
                    <option value="week">Last 7 days</option>
                    <option value="month">Last 30 days</option>
                </NativeSelect>
            </div>
        </div>
    );
}

function useOverviewData(period: AnalyticsPeriod, stationId: string) {
    const overviewQuery = useQuery({
        queryKey: ["crystal", "overview"],
        queryFn: ({ signal }) => crystalApi.overview(signal),
    });
    const stationsQuery = useQuery({
        queryKey: ["crystal", "stations"],
        queryFn: ({ signal }) => crystalApi.listStations(signal),
    });
    const camerasQuery = useCrystalCameras();
    const analyticsQuery = useCrystalAnalytics({ period, stationId: stationId || undefined, recentLimit: 5 });
    const readinessQuery = useQuery({
        queryKey: ["crystal", "production-readiness"],
        queryFn: ({ signal }) => crystalApi.productionReadiness(signal),
        staleTime: 30_000,
    });
    return { overviewQuery, stationsQuery, camerasQuery, analyticsQuery, readinessQuery };
}

function OverviewDashboard({
    period,
    stationId,
    setPeriod,
    setStationId,
    data,
}: {
    period: AnalyticsPeriod;
    stationId: string;
    setPeriod: (period: AnalyticsPeriod) => void;
    setStationId: (stationId: string) => void;
    data: ReturnType<typeof useOverviewData>;
}) {
    const { analyticsQuery, stationsQuery, camerasQuery, readinessQuery } = data;
    const analytics = analyticsQuery.data;
    const stations = stationsQuery.data ?? [];
    return (
        <>
            <OverviewToolbar
                readinessStatus={readinessQuery.data?.status}
                counts={analytics?.counts ?? ZERO_COUNTS}
                stationId={stationId}
                stations={stations}
                period={period}
                onStationChange={setStationId}
                onPeriodChange={setPeriod}
            />
            <AnalyticsKpiGrid analytics={analytics} />
            <StationSection stations={stations} cameras={camerasQuery.data ?? []} />
            <LineChartCard
                title="Operational yield"
                description="accepted / (accepted + rejected); excludes review, error, and pending"
                data={buildChartData(analytics, period)}
                xKey="time"
                series={[{ dataKey: "yield", label: "Operational yield (%)", color: "var(--success)" }]}
                height={220}
                className="min-w-0"
            />
            <RecentAttention inspections={analytics?.recent_attention ?? []} />
        </>
    );
}

export default function DashboardPage() {
    const [period, setPeriod] = useState<AnalyticsPeriod>("today");
    const [stationId, setStationId] = useState<string>("");
    const data = useOverviewData(period, stationId);
    const { analyticsQuery, overviewQuery, stationsQuery, camerasQuery } = data;
    const dataQueries = [overviewQuery, stationsQuery, camerasQuery, analyticsQuery];
    const overviewError = crystalErrorPresentation(
        overviewQuery.error ?? analyticsQuery.error,
        "Crystal workspace unavailable",
        "Could not load the Crystal workspace.",
    );

    return (
        <PageShell width="wide">
            <Stack gap="md">
                <QueryBoundary
                    isLoading={dataQueries.some((query) => query.isLoading)}
                    isError={dataQueries.some((query) => query.isError)}
                    error={dataQueries.find((query) => query.error)?.error}
                    errorTitle={overviewError.title}
                    errorDescription={overviewError.description}
                    onRetry={() => void analyticsQuery.refetch()}
                >
                    <OverviewDashboard
                        period={period}
                        stationId={stationId}
                        setPeriod={setPeriod}
                        setStationId={setStationId}
                        data={data}
                    />
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
