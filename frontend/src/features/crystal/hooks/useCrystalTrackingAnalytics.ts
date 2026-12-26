import { useQuery } from "@tanstack/react-query";
import { crystalApi, type CrystalTrackingAnalyticsOptions } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { periodToWindow, type AnalyticsPeriod } from "./useCrystalAnalytics";

export function useCrystalTrackingAnalytics(options: {
    period: AnalyticsPeriod;
    stationId?: string;
    cameraId?: string;
}) {
    const window = periodToWindow(options.period);
    const request: CrystalTrackingAnalyticsOptions = {
        stationId: options.stationId,
        cameraId: options.cameraId,
        start: window.start,
        end: window.end,
        recentLimit: 100,
    };
    return useQuery({
        queryKey: queryKeys.crystal.trackingAnalyticsSummary({
            period: options.period,
            stationId: options.stationId ?? null,
            cameraId: options.cameraId ?? null,
            start: window.start,
            end: window.end,
        }),
        queryFn: ({ signal }) => crystalApi.trackingAnalyticsSummary(request, signal),
        refetchInterval: 15_000,
        staleTime: 10_000,
    });
}
