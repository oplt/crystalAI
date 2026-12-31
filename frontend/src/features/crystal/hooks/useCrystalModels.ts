import { useQuery } from "@tanstack/react-query";
import { crystalApi, type CrystalModelDetail } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";
import type { CrystalApprovedVersion } from "../types";

export function useCrystalModels() {
    const listQuery = useQuery({
        queryKey: queryKeys.crystal.modelsAll,
        queryFn: ({ signal }) => crystalApi.listModels(signal),
        staleTime: QUERY_STALE_TIMES.crystalOverview,
        refetchInterval: (query) =>
            query.state.data?.some((model) => model.versions.some((version) => version.status === "converting"))
                ? 1_500
                : false,
        refetchIntervalInBackground: false,
    });
    const models = listQuery.data ?? [];
    const details: CrystalModelDetail[] = models;
    const approvedVersions: CrystalApprovedVersion[] = details.flatMap((detail) =>
        (detail.versions ?? [])
            .filter((version) => version.status.toLowerCase() === "approved")
            .map((version) => ({ model: detail, version })),
    );
    const error = listQuery.error ?? null;

    return {
        listQuery,
        models,
        details,
        approvedVersions,
        isLoading: listQuery.isLoading,
        isError: listQuery.isError,
        error,
        refetch: () => listQuery.refetch(),
    };
}
