import { useQueries, useQuery } from "@tanstack/react-query";
import { crystalApi, type CrystalModelDetail } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";
import type { CrystalApprovedVersion } from "../types";

export function useCrystalModels() {
    const listQuery = useQuery({
        queryKey: queryKeys.crystal.modelsAll,
        queryFn: ({ signal }) => crystalApi.listModels(signal),
        staleTime: QUERY_STALE_TIMES.crystalOverview,
    });
    const models = listQuery.data ?? [];
    const detailQueries = useQueries({
        queries: models.map((model) => ({
            queryKey: queryKeys.crystal.model(model.id),
            queryFn: ({ signal }: { signal: AbortSignal }) => crystalApi.getModel(model.id, signal),
            staleTime: QUERY_STALE_TIMES.crystalOverview,
            refetchInterval: (query: { state: { data?: CrystalModelDetail } }) =>
                query.state.data?.versions.some((version) => version.status === "converting") ? 1_500 : false,
            refetchIntervalInBackground: false,
        })),
    });
    const details = detailQueries
        .map((query) => query.data)
        .filter((detail): detail is CrystalModelDetail => Boolean(detail));
    const approvedVersions: CrystalApprovedVersion[] = details.flatMap((detail) =>
        (detail.versions ?? [])
            .filter((version) => version.status.toLowerCase() === "approved")
            .map((version) => ({ model: detail, version })),
    );
    const error = listQuery.error ?? detailQueries.find((query) => query.error)?.error ?? null;

    return {
        listQuery,
        detailQueries,
        models,
        details,
        approvedVersions,
        isLoading: listQuery.isLoading || detailQueries.some((query) => query.isLoading),
        isError: listQuery.isError || detailQueries.some((query) => query.isError),
        error,
        refetch: async () => {
            await listQuery.refetch();
            await Promise.all(detailQueries.map((query) => query.refetch()));
        },
    };
}
