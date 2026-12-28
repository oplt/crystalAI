import { useCallback, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
    crystalApi,
    type CrystalInspectionCreateInput,
    type CrystalInspectionHistoryOptions,
    type CrystalInspectionStatus,
} from "@/api/crystal";
import { queryKeys, type CrystalInspectionHistoryParams } from "@/lib/queryKeys";
import { CRYSTAL_EVIDENCE_GC_TIME_MS, QUERY_STALE_TIMES } from "@/lib/queryTiming";

const ACTIVE_STATUSES = new Set(["QUEUED", "RUNNING"]);
const ACTIVE_POLL_MS = 2_000;

export function isInspectionActive(status: string | null | undefined): boolean {
    return Boolean(status && ACTIVE_STATUSES.has(status));
}

export function useInspectionHistory(
    options: CrystalInspectionHistoryOptions & { limit: number; offset: number; cursor?: string },
) {
    const params: CrystalInspectionHistoryParams = {
        status: options.status,
        decision: options.decision,
        limit: options.limit,
        offset: options.offset,
        cursor: options.cursor ?? null,
    };
    return useQuery({
        queryKey: queryKeys.crystal.inspectionHistory(params),
        queryFn: ({ signal }) => crystalApi.listInspectionHistory(options, signal),
        placeholderData: (previous) => previous,
    });
}

export function useInspectionDetail(inspectionId: string) {
    const statusQuery = useQuery({
        queryKey: queryKeys.crystal.inspection(undefined, inspectionId),
        queryFn: ({ signal }) => crystalApi.getInspection(inspectionId, signal),
        enabled: Boolean(inspectionId),
        refetchInterval: (query) => {
            if (query.state.status === "error") return false;
            const status = query.state.data?.status;
            return !status || isInspectionActive(status) ? ACTIVE_POLL_MS : false;
        },
        refetchIntervalInBackground: false,
    });
    const terminal = Boolean(statusQuery.data && !isInspectionActive(statusQuery.data.status));
    const resultQuery = useQuery({
        queryKey: queryKeys.crystal.inspectionResult(undefined, inspectionId),
        queryFn: ({ signal }) => crystalApi.getInspectionResult(inspectionId, signal),
        enabled: Boolean(inspectionId && terminal),
    });
    const evidenceQuery = useQuery({
        queryKey: queryKeys.crystal.evidence(inspectionId),
        queryFn: ({ signal }) => crystalApi.getInspectionEvidence(inspectionId, signal),
        enabled: Boolean(inspectionId),
        staleTime: QUERY_STALE_TIMES.crystalEvidence,
        gcTime: CRYSTAL_EVIDENCE_GC_TIME_MS,
    });
    return { statusQuery, resultQuery, evidenceQuery };
}

export function useCrystalInspectionWorkspace(_projectId: string | undefined, routeInspectionId?: string) {
    const queryClient = useQueryClient();
    const [selection, setSelection] = useState<{ inspectionId: string } | null>(null);
    const activeInspectionId = routeInspectionId ?? selection?.inspectionId ?? null;
    const detail = useInspectionDetail(activeInspectionId ?? "");
    const createMutation = useMutation({
        mutationFn: (input: CrystalInspectionCreateInput) => crystalApi.createInspection(input),
        onSuccess: async (inspection) => {
            queryClient.setQueryData(queryKeys.crystal.inspection(undefined, inspection.id), inspection);
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.inspectionHistoryAll }),
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.inspectionsAll }),
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.overview() }),
            ]);
        },
    });
    const selectInspection = useCallback((inspectionId: string) => setSelection({ inspectionId }), []);

    return {
        ...detail,
        activeInspectionId,
        selectInspection,
        createMutation,
        createdInspection: createMutation.data as CrystalInspectionStatus | undefined,
    };
}
