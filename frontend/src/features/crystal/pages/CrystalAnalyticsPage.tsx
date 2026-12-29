import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, ArrowRightLeft, CircleDot, Clock3, DoorOpen } from "lucide-react";
import { crystalApi, type CrystalTrackingEvent, type CrystalTrackingEventCount } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/native-select";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { useCrystalTrackingAnalytics } from "../hooks/useCrystalTrackingAnalytics";
import type { AnalyticsPeriod } from "../hooks/useCrystalAnalytics";

const ZERO_EVENTS = { line_crossing: 0, zone_enter: 0, zone_exit: 0, dwell: 0 };

function eventCounts(counts: CrystalTrackingEventCount[]) {
    return counts.reduce(
        (totals, event) => {
            totals[event.event_type] += event.count;
            return totals;
        },
        { ...ZERO_EVENTS },
    );
}

function EventSummaryCard({ label, value, icon }: { label: string; value: number; icon: ReactNode }) {
    return (
        <Card>
            <CardContent className="py-4">
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                    {icon}
                    <span>{label}</span>
                </div>
                <p className="mt-2 text-2xl/8 font-semibold tabular-nums">{value.toLocaleString()}</p>
            </CardContent>
        </Card>
    );
}

function ZoneCountsSection({ counts }: { counts: CrystalTrackingEventCount[] }) {
    return (
        <SectionCard
            descriptionAsTooltip
            title="Zone counts"
            description="Counts grouped by configured zone and event type."
        >
            {counts.length ? (
                <div className="divide-y divide-border">
                    {counts.map((item) => (
                        <div
                            key={`${item.zone_id}:${item.event_type}`}
                            className="flex items-center justify-between gap-3 py-3 text-sm"
                        >
                            <span className="min-w-0 flex-1 truncate">
                                {item.zone_name || item.zone_id}
                                <span className="ml-2 text-xs text-muted-foreground">
                                    {item.event_type.replaceAll("_", " ")}
                                </span>
                            </span>
                            <span className="tabular-nums text-muted-foreground">{item.count.toLocaleString()}</span>
                        </div>
                    ))}
                </div>
            ) : (
                <EmptyState
                    icon={<CircleDot aria-hidden="true" />}
                    title="No zone events in this window"
                    description="Configure tracking zones on the station and enable tracking in the camera runtime."
                />
            )}
        </SectionCard>
    );
}

function RecentTrackingEventsSection({ events }: { events: CrystalTrackingEvent[] }) {
    return (
        <SectionCard
            descriptionAsTooltip
            title="Recent tracking events"
            description="Persisted transitions with camera/session-scoped track IDs."
        >
            {events.length ? (
                <div className="divide-y divide-border">
                    {events.map((item) => (
                        <div key={item.id} className="flex flex-wrap items-center gap-2 py-3 text-sm">
                            <Badge variant="outline">{item.event_type.replaceAll("_", " ")}</Badge>
                            <span className="min-w-0 flex-1 truncate">{item.zone_name || item.zone_id}</span>
                            <span className="text-xs text-muted-foreground">
                                {new Date(item.occurred_at).toLocaleString()}
                            </span>
                            <span className="max-w-36 truncate font-mono text-xs text-muted-foreground">
                                {item.track_id}
                            </span>
                        </div>
                    ))}
                </div>
            ) : (
                <EmptyState
                    icon={<Activity aria-hidden="true" />}
                    title="No recent events"
                    description="Tracking events will appear as the continuous camera runtime detects configured zone transitions."
                />
            )}
        </SectionCard>
    );
}

function useTrackingAnalyticsPageState() {
    const [period, setPeriod] = useState<AnalyticsPeriod>("today");
    const [stationId, setStationId] = useState("");
    const [cameraId, setCameraId] = useState("");
    const stations = useQuery({
        queryKey: ["crystal", "stations"],
        queryFn: ({ signal }) => crystalApi.listStations(signal),
    });
    const cameras = useQuery({
        queryKey: ["crystal", "cameras"],
        queryFn: ({ signal }) => crystalApi.listCameras(signal),
    });
    const analytics = useCrystalTrackingAnalytics({
        period,
        stationId: stationId || undefined,
        cameraId: cameraId || undefined,
    });
    const counts = eventCounts(analytics.data?.counts ?? []);
    const matchingCameras = (cameras.data ?? []).filter((camera) => !stationId || camera.station_id === stationId);
    const zoneCounts = analytics.data?.counts ?? [];
    const eventRows = analytics.data?.recent_events ?? [];

    return {
        analytics,
        cameraId,
        counts,
        eventRows,
        matchingCameras,
        period,
        setCameraId,
        setPeriod,
        setStationId,
        stationId,
        stations,
        zoneCounts,
    };
}

export default function CrystalAnalyticsPage() {
    const {
        analytics,
        cameraId,
        counts,
        eventRows,
        matchingCameras,
        period,
        setCameraId,
        setPeriod,
        setStationId,
        stationId,
        stations,
        zoneCounts,
    } = useTrackingAnalyticsPageState();

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <PageHeader
                    title="Camera analytics"
                    description="Single-camera track continuity and persisted line and zone events. Coordinates remain in image pixels."
                    icon={<Activity aria-hidden="true" />}
                />
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                        <NativeSelect
                            aria-label="Analytics period"
                            className="h-9 w-32"
                            value={period}
                            onChange={(event) => setPeriod(event.target.value as AnalyticsPeriod)}
                        >
                            <option value="today">Last 24 hours</option>
                            <option value="week">Last 7 days</option>
                            <option value="month">Last 30 days</option>
                        </NativeSelect>
                        <NativeSelect
                            aria-label="Station filter"
                            className="h-9 w-44"
                            value={stationId}
                            onChange={(event) => {
                                setStationId(event.target.value);
                                setCameraId("");
                            }}
                        >
                            <option value="">All stations</option>
                            {(stations.data ?? []).map((station) => (
                                <option key={station.id} value={station.id}>
                                    {station.name}
                                </option>
                            ))}
                        </NativeSelect>
                        <NativeSelect
                            aria-label="Camera filter"
                            className="h-9 w-44"
                            value={cameraId}
                            onChange={(event) => setCameraId(event.target.value)}
                        >
                            <option value="">All cameras</option>
                            {matchingCameras.map((camera) => (
                                <option key={camera.id} value={camera.id}>
                                    {camera.name}
                                </option>
                            ))}
                        </NativeSelect>
                    </div>
                    <Badge variant="outline">Image-space only · no cross-camera identity</Badge>
                </div>
                <QueryBoundary
                    isLoading={analytics.isLoading}
                    isError={analytics.isError}
                    error={analytics.error}
                    errorTitle="Camera analytics unavailable"
                    errorFallback="Could not load tracking events."
                    onRetry={() => void analytics.refetch()}
                    loadingFallback={<LoadingState label="Loading camera analytics" />}
                >
                    <div className="grid w-full min-w-0 grid-cols-1 items-stretch gap-[var(--layout-gap,0.75rem)] @min-[640px]/page-content:grid-cols-4">
                        <EventSummaryCard
                            label="Zone events"
                            value={analytics.data?.total_events ?? 0}
                            icon={<Activity aria-hidden="true" className="size-4" />}
                        />
                        <EventSummaryCard
                            label="Line crossings"
                            value={counts.line_crossing}
                            icon={<ArrowRightLeft aria-hidden="true" className="size-4" />}
                        />
                        <EventSummaryCard
                            label="Zone entries / exits"
                            value={counts.zone_enter + counts.zone_exit}
                            icon={<DoorOpen aria-hidden="true" className="size-4" />}
                        />
                        <EventSummaryCard
                            label="Dwell events"
                            value={counts.dwell}
                            icon={<Clock3 aria-hidden="true" className="size-4" />}
                        />
                    </div>
                    <ResponsiveCardGrid columns={2}>
                        <ZoneCountsSection counts={zoneCounts} />
                        <RecentTrackingEventsSection events={eventRows} />
                    </ResponsiveCardGrid>
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
