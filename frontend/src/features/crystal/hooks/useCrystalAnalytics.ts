import { useQuery } from "@tanstack/react-query";
import { crystalApi, type CrystalAnalyticsSummaryOptions } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";

export type AnalyticsPeriod = "today" | "week" | "month";

export function periodToWindow(period: AnalyticsPeriod): { start: string; end: string; bucket: "hour" | "day" } {
    const end = new Date();
    end.setSeconds(0, 0);
    const start = new Date(end);
    if (period === "today") {
        start.setHours(start.getHours() - 24);
        return { start: start.toISOString(), end: end.toISOString(), bucket: "hour" };
    }
    if (period === "week") {
        start.setDate(start.getDate() - 7);
        return { start: start.toISOString(), end: end.toISOString(), bucket: "day" };
    }
    start.setDate(start.getDate() - 30);
    return { start: start.toISOString(), end: end.toISOString(), bucket: "day" };
}

export function useCrystalAnalytics(options: { period: AnalyticsPeriod; stationId?: string; recentLimit?: number }) {
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    const bucket: "hour" | "day" = options.period === "today" ? "hour" : "day";
    const queryOptions: CrystalAnalyticsSummaryOptions = {
        stationId: options.stationId || undefined,
        timezone,
        bucket,
        recentLimit: options.recentLimit ?? 5,
    };
    return useQuery({
        queryKey: queryKeys.crystal.analyticsSummary({
            period: options.period,
            stationId: options.stationId ?? null,
            timezone,
            bucket,
            recentLimit: queryOptions.recentLimit,
        }),
        queryFn: ({ signal }) => {
            const window = periodToWindow(options.period);
            return crystalApi.analyticsSummary(
                {
                    ...queryOptions,
                    start: window.start,
                    end: window.end,
                    bucket: window.bucket,
                },
                signal,
            );
        },
        staleTime: 15_000,
    });
}
