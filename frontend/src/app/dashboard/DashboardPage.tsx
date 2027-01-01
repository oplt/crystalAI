import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "@/lib/toast";
import { Camera, ChevronRight, CircleAlert, CircleX, Eye, Factory, Play, Loader2 } from "lucide-react";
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
import {
    useCrystalCameraHealth,
    useCrystalCameraPreview,
    useCrystalCameras,
} from "@/features/crystal/hooks/useCrystalCameras";
import { useCrystalCameraStream } from "@/features/crystal/hooks/useCrystalCameraStream";
import { useObjectUrl } from "@/features/crystal/hooks/useObjectUrl";
import type { RuntimeDetection } from "@/lib/generated/types";
import { DetectionOverlay } from "@/features/crystal/components/DetectionOverlay";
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

function sentenceCase(value: string): string {
    const text = value.replaceAll("_", " ");
    return text.charAt(0).toUpperCase() + text.slice(1);
}

function previewPlaceholder(enabled: boolean, offline: boolean, connecting: boolean): string {
    if (!enabled) return "Camera is inactive";
    if (offline) return "Camera is offline";
    return connecting ? "Connecting to camera…" : "No image yet";
}

function stationPreviewStatus(
    stream: { frame?: Blob; error?: unknown; isLoading: boolean },
    cameraStatus: string,
): { live: boolean; label: string } {
    const live = Boolean(stream.frame) && !stream.error && !stream.isLoading;
    const status = stream.error ? "offline" : stream.isLoading ? "connecting" : cameraStatus;
    return { live, label: live ? "Live" : sentenceCase(status) };
}

function StationPreviewMedia({
    camera,
    imageUrl,
    live,
    detections,
    imageWidth,
    imageHeight,
    placeholder,
}: {
    camera: CrystalCamera;
    imageUrl?: string;
    live: boolean;
    detections: readonly RuntimeDetection[];
    imageWidth?: number;
    imageHeight?: number;
    placeholder: string;
}) {
    const alt = `${live ? "Live view" : "Last image"} from ${camera.name}`;
    let content;
    if (!imageUrl) {
        content = (
            <div className="grid place-content-center justify-items-center gap-2 text-sm text-muted-foreground">
                <Camera aria-hidden="true" className="size-8" />
                <span>{placeholder}</span>
            </div>
        );
    } else if (detections.length > 0) {
        content = (
            <DetectionOverlay
                imageUrl={imageUrl}
                alt={alt}
                detections={detections}
                imageWidth={imageWidth}
                imageHeight={imageHeight}
                className="size-full object-cover"
            />
        );
    } else {
        content = <img src={imageUrl} alt={alt} className="size-full object-cover" />;
    }
    return (
        <>
            <div className="relative grid aspect-[16/9] overflow-hidden rounded-sm border border-border bg-muted">
                {content}
                {imageUrl && !live ? (
                    <Badge variant="warning" className="absolute left-2 top-2">
                        Saved image, not live
                    </Badge>
                ) : null}
            </div>
            <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground">
                <span>{camera.name}</span>
                <span>{camera.source_type.toUpperCase()}</span>
                {detections.length > 0 && (
                    <span className="text-success-deep">
                        {detections.length} detection{detections.length !== 1 ? "s" : ""}
                    </span>
                )}
            </div>
        </>
    );
}

function RuntimeStatus({ live, label }: { live: boolean; label: string }) {
    return (
        <span
            className={`inline-flex items-center gap-1.5 text-xs font-medium ${live ? "text-success-deep" : "text-muted-foreground"}`}
        >
            <span className={`size-2 rounded-full ${live ? "bg-success" : "bg-muted-foreground"}`} />
            {label}
        </span>
    );
}

function RunDetectionButton({
    pending,
    disabled,
    onStart,
}: {
    pending: boolean;
    disabled: boolean;
    onStart: () => void;
}) {
    return (
        <Button
            variant="outline"
            size="sm"
            onClick={onStart}
            disabled={pending || disabled}
            title="Start continuous inference runtime"
        >
            {pending ? (
                <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />
            ) : (
                <Play aria-hidden="true" className="size-3.5" />
            )}
            {pending ? "Starting…" : "Run detection"}
        </Button>
    );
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
    const healthQuery = useCrystalCameraHealth(camera.id, enabled, camera.status);
    const imageUrl = useObjectUrl(stream.frame ?? previewQuery.data);
    const { live, label } = stationPreviewStatus(stream, camera.status);
    const queryClient = useQueryClient();
    const startRuntime = useMutation({
        mutationFn: () => crystalApi.startCameraRuntime(camera.id),
        onSuccess: (data) => {
            toast.success(data.message || "Detection runtime started");
            queryClient.invalidateQueries({ queryKey: ["crystal", "cameras"] });
            queryClient.invalidateQueries({ queryKey: ["crystal", "camera-health", camera.id] });
        },
        onError: (error) => {
            toast.error(error instanceof Error ? error.message : "Failed to start runtime");
        },
    });
    const latest = healthQuery.data?.latest_result;
    const detections = latest?.detections ?? [];
    return (
        <Card className="overflow-hidden">
            <CardHeader className="flex-row items-center justify-between gap-2">
                <CardTitle as="h3" className="text-base">
                    {stationName}
                </CardTitle>
                <div className="flex items-center gap-2">
                    <RunDetectionButton
                        pending={startRuntime.isPending}
                        disabled={!enabled}
                        onStart={() => startRuntime.mutate()}
                    />
                    <RuntimeStatus live={live} label={label} />
                </div>
            </CardHeader>
            <CardContent className="pt-0">
                <StationPreviewMedia
                    camera={camera}
                    imageUrl={imageUrl}
                    live={live}
                    detections={detections}
                    imageWidth={latest?.image_width}
                    imageHeight={latest?.image_height}
                    placeholder={previewPlaceholder(enabled, Boolean(stream.error), stream.isLoading)}
                />
            </CardContent>
        </Card>
    );
}

function StationSection({ stations, cameras }: { stations: CrystalStation[]; cameras: CrystalCamera[] }) {
    const total = stations.length || cameras.length;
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
                        title="Set up your first station"
                        description="Add a station and connect a camera to see live images and results here."
                        action={
                            <Button render={<Link to={ROUTES.crystalStations} />} nativeButton={false}>
                                Add station
                            </Button>
                        }
                    />
                </CardContent>
            </Card>
        );
    }
    return (
        <section aria-label="Stations" className="space-y-2">
            <div className="flex items-center justify-between gap-2">
                <h2 className="text-base font-semibold">Stations</h2>
                <Button variant="ghost" size="sm" render={<Link to={ROUTES.crystalStations} />} nativeButton={false}>
                    {total > cameraStations.length ? `View all ${total}` : "Manage stations"}
                </Button>
            </div>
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
                                <Badge variant="outline">{sentenceCase(station?.status ?? "")}</Badge>
                            </CardHeader>
                            <CardContent>
                                <div className="grid aspect-[16/9] place-items-center rounded-sm border border-border bg-muted text-sm text-muted-foreground">
                                    No camera assigned
                                </div>
                            </CardContent>
                        </Card>
                    ),
                )}
            </ResponsiveCardGrid>
        </section>
    );
}

const ATTENTION = {
    FAIL: { label: "Rejected", icon: CircleX, tone: "text-destructive-deep" },
    REVIEW: { label: "Needs manual review", icon: Eye, tone: "text-foreground" },
    ERROR: { label: "Inspection error", icon: CircleAlert, tone: "text-muted-foreground" },
};

function RecentAttention({ inspections, period }: { inspections: CrystalInspectionStatus[]; period: AnalyticsPeriod }) {
    return (
        <Card className="min-w-0">
            <CardHeader className="flex-row items-center justify-between">
                <CardTitle as="h3">Recent failures and reviews</CardTitle>
                <Button variant="ghost" size="sm" render={<Link to={ROUTES.crystalHistory} />} nativeButton={false}>
                    View all history
                </Button>
            </CardHeader>
            <CardContent>
                {inspections.length ? (
                    <ul className="divide-y divide-border">
                        {inspections.map((inspection) => {
                            const {
                                label,
                                icon: Icon,
                                tone,
                            } = inspection.decision === "FAIL"
                                ? ATTENTION.FAIL
                                : inspection.decision === "REVIEW"
                                  ? ATTENTION.REVIEW
                                  : ATTENTION.ERROR;
                            return (
                                <li key={inspection.id}>
                                    <Link
                                        to={inspectionPath(inspection.id)}
                                        className="flex items-center gap-3 rounded-sm py-3 text-sm hover:text-link-text focus-visible:outline-2 focus-visible:outline-offset-2"
                                    >
                                        <Icon aria-hidden="true" className={`size-4 shrink-0 ${tone}`} />
                                        <span className="min-w-0 flex-1 truncate">{label}</span>
                                        <time
                                            dateTime={inspection.created_at}
                                            className="shrink-0 text-muted-foreground"
                                        >
                                            {new Date(inspection.created_at).toLocaleString([], {
                                                ...(period === "today" ? {} : { month: "short", day: "numeric" }),
                                                hour: "2-digit",
                                                minute: "2-digit",
                                            })}
                                        </time>
                                        <ChevronRight
                                            aria-hidden="true"
                                            className="size-4 shrink-0 text-muted-foreground"
                                        />
                                    </Link>
                                </li>
                            );
                        })}
                    </ul>
                ) : (
                    <p className="py-4 text-sm text-muted-foreground">
                        Nothing to check. No failures, reviews or errors in this period.
                    </p>
                )}
            </CardContent>
        </Card>
    );
}

function excludedCounts(counts: CrystalInspectionAnalyticsSummary["counts"]): string[] {
    const excluded: string[] = [];
    if (counts.review) excluded.push(`${counts.review.toLocaleString()} in review`);
    if (counts.error) excluded.push(`${counts.error.toLocaleString()} with errors`);
    if (counts.pending) excluded.push(`${counts.pending.toLocaleString()} pending`);
    return excluded;
}

function buildKpiCards(analytics: CrystalInspectionAnalyticsSummary | undefined) {
    const counts = analytics?.counts ?? ZERO_COUNTS;
    const yieldPct = analytics?.operational_yield_pct;
    const excluded = excludedCounts(counts);
    const passRateHint = excluded.length > 0 ? `Not counted: ${excluded.join(", ")}` : "Passed vs. rejected";
    const passRate = yieldPct == null ? "—" : `${yieldPct.toFixed(1)}%`;
    return [
        ["Inspections", counts.total.toLocaleString(), `${counts.completed.toLocaleString()} completed`],
        ["Pass rate", passRate, passRateHint],
        ["Rejected", counts.failed.toLocaleString(), `${counts.passed.toLocaleString()} passed`],
        ["Avg. analysis time", formatLatency(analytics?.average_inference_ms), "Per inspection"],
    ] as const;
}

function AnalyticsKpiGrid({ analytics }: { analytics: CrystalInspectionAnalyticsSummary | undefined }) {
    const cards = buildKpiCards(analytics);
    return (
        <div className="grid w-full min-w-0 grid-cols-2 items-stretch gap-[var(--layout-gap,0.75rem)] @min-[640px]/page-content:grid-cols-4">
            {cards.map(([label, value, hint]) => (
                <Card key={label} className="min-h-28">
                    <CardContent className="py-5">
                        <p className="text-sm text-muted-foreground">{label}</p>
                        <p className="mt-2 text-2xl/8 font-semibold tracking-[-0.48px] [font-variant-numeric:tabular-nums]">
                            {value}
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
                    </CardContent>
                </Card>
            ))}
        </div>
    );
}

function OverviewToolbar(props: {
    readinessStatus: string | undefined;
    stationId: string;
    stations: CrystalStation[];
    period: AnalyticsPeriod;
    onStationChange: (value: string) => void;
    onPeriodChange: (value: AnalyticsPeriod) => void;
}) {
    const { readinessStatus, stationId, stations, period, onStationChange, onPeriodChange } = props;
    return (
        <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
                <h1 className="text-xl font-semibold">Inspection overview</h1>
                {readinessStatus ? (
                    <Badge variant={readinessStatus === "hardened" ? "success" : "warning"}>
                        System: {sentenceCase(readinessStatus)}
                    </Badge>
                ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
                <NativeSelect
                    aria-label="Station"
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
                    aria-label="Time period"
                    className="h-9 w-32"
                    value={period}
                    onChange={(event) => onPeriodChange(event.target.value as AnalyticsPeriod)}
                >
                    <option value="today">Last 24 hours</option>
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
                stationId={stationId}
                stations={stations}
                period={period}
                onStationChange={setStationId}
                onPeriodChange={setPeriod}
            />
            <AnalyticsKpiGrid analytics={analytics} />
            <StationSection
                stations={stationId ? stations.filter((station) => String(station.id) === stationId) : stations}
                cameras={camerasQuery.data ?? []}
            />
            <div className="grid min-w-0 gap-[var(--layout-gap,0.75rem)] @min-[960px]/page-content:grid-cols-[2fr_1fr]">
                <LineChartCard
                    title="Pass rate over time"
                    description="Share of passed among passed and rejected inspections. Reviews, errors and pending are not counted."
                    data={buildChartData(analytics, period)}
                    xKey="time"
                    series={[{ dataKey: "yield", label: "Pass rate (%)", color: "var(--success)" }]}
                    height={220}
                    className="min-w-0"
                />
                <RecentAttention inspections={analytics?.recent_attention ?? []} period={period} />
            </div>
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
        "Dashboard didn’t load",
        "Check your connection, then try again.",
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
                    onRetry={() => dataQueries.forEach((query) => void query.refetch())}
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
