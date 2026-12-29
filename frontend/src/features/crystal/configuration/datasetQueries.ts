import { useQuery } from "@tanstack/react-query";
import { crystalApi, type CrystalDatasetVersion } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";

export function useDatasetVersions(datasetId: string) {
    return useQuery({
        queryKey: queryKeys.crystal.datasetVersions(datasetId),
        enabled: Boolean(datasetId),
        queryFn: ({ signal }) => crystalApi.listDatasetVersions(datasetId, signal),
        staleTime: QUERY_STALE_TIMES.crystalOverview,
    });
}

export function latestDatasetVersion(versions: readonly CrystalDatasetVersion[]) {
    return [...versions].sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
}

export function snapshotCounts(version: CrystalDatasetVersion | undefined) {
    if (!version) return { images: "—", classes: "—" };
    return {
        images: version.train_count + version.validation_count + version.test_count,
        classes: Array.isArray(version.manifest_json.classes) ? version.manifest_json.classes.length : "—",
    };
}
