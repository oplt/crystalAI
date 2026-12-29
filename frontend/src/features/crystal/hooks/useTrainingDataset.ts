import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";
import { useDatasetVersions } from "../configuration/datasetQueries";
import { supportedTrainingVersions } from "../components/trainingUtils";

export function useTrainingDataset() {
    const [datasetId, setDatasetId] = useState("");
    const [versionId, setVersionId] = useState("");
    const datasets = useQuery({
        queryKey: queryKeys.crystal.datasets,
        queryFn: ({ signal }) => crystalApi.listDatasets(signal),
        staleTime: QUERY_STALE_TIMES.crystalOverview,
    });
    const activeId = datasets.data?.some((dataset) => dataset.id === datasetId)
        ? datasetId
        : (datasets.data?.[0]?.id ?? "");
    const versions = useDatasetVersions(activeId);
    const published = supportedTrainingVersions(versions.data ?? []);
    const version = published.find((item) => item.id === versionId) ?? published[0];
    return {
        datasets,
        versions,
        published,
        version,
        datasetId: activeId,
        selectDataset: (id: string) => {
            setDatasetId(id);
            setVersionId("");
        },
        selectVersion: setVersionId,
    };
}
