import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";

export function useCrystalProjects() {
    const [selectedProjectId, setSelectedProjectId] = useState("");
    const overviewQuery = useQuery({
        queryKey: queryKeys.crystal.overview(),
        queryFn: ({ signal }) => crystalApi.overview(undefined, signal),
        staleTime: QUERY_STALE_TIMES.crystalOverview,
    });
    const projects = overviewQuery.data?.projects ?? [];
    const projectId = projects.some((project) => project.id === selectedProjectId)
        ? selectedProjectId
        : (projects[0]?.id ?? "");

    return {
        overviewQuery,
        projects,
        projectId,
        selectedProjectId: projectId,
        setSelectedProjectId,
    };
}
