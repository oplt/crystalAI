import { useCallback, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
    crystalApi,
    type CrystalInspectionCreateInput,
    type CrystalInspectionHistory,
    type CrystalInspectionHistoryOptions,
    type CrystalInspectionStatus,
} from "@/api/crystal";
import { queryKeys, type CrystalInspectionHistoryParams } from "@/lib/queryKeys";

const ACTIVE_STATUSES = new Set(["QUEUED", "RUNNING"]);
const ACTIVE_POLL_MS = 2_000;

export function isInspectionActive(status: string | null | undefined): boolean {
    return Boolean(status && ACTIVE_STATUSES.has(status));
}

const ALL_INSPECTIONS_PAGE_SIZE = 100;
const INSPECTION_PAGE_CONCURRENCY = 4;

async function listAllInspections(signal: AbortSignal) {
    const first = await crystalApi.listInspectionHistory(
        { limit: ALL_INSPECTIONS_PAGE_SIZE, offset: 0 },
        signal,
    );
    const pageCount = Math.max(1, Math.ceil(first.total / ALL_INSPECTIONS_PAGE_SIZE));
    const offsets = Array.from({ length: pageCount - 1 }, (_, index) => (index + 1) * ALL_INSPECTIONS_PAGE_SIZE);
    const pages: CrystalInspectionHistory[] = [];
    for (let start = 0; start < offsets.length; start += INSPECTION_PAGE_CONCURRENCY) {
        const chunk = await Promise.all(
            offsets.slice(start, start + INSPECTION_PAGE_CONCURRENCY).map((offset) => {
                signal.throwIfAborted();
                return crystalApi.listInspectionHistory(
                    { limit: ALL_INSPECTIONS_PAGE_SIZE, offset },
                    signal,
                );
            }),
        );
        pages.push(...chunk);
    }
    return [...first.items, ...pages.flatMap((page) => page.items)];
}

export function useAllInspectionHistory() {
    return useQuery({
        queryKey: queryKeys.crystal.inspectionsAll,
        queryFn: ({ signal }) => listAllInspections(signal),
    });
}

export function useInspectionHistory(options: CrystalInspectionHistoryOptions & { limit: number; offset: number }) {
    const params: CrystalInspectionHistoryParams = {
        status: options.status,
        decision: options.decision,
        limit: options.limit,
        offset: options.offset,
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
        staleTime: Number.POSITIVE_INFINITY,
    });
    return { statusQuery, resultQuery, evidenceQuery };
}

export function useCrystalInspectionWorkspace(_projectId: string | undefined, routeInspectionId?: string) {
    const queryClient = useQueryClient();
    const [selection, setSelection] = useState<{ inspectionId: string } | null>(null);
    const activeInspectionId = routeInspectionId ?? selection?.inspectionId ?? null;
    const detail = useInspectionDetail(activeInspectionId ?? "");
    const createMutation = useMutation({
        mutationFn: (input: CrystalInspectionCreateInput) =>
            crystalApi.createInspection(input),
        onSuccess: async (inspection) => {
            setSelection({ inspectionId: inspection.id });
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.inspectionHistoryAll }),
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.inspectionsAll }),
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.overview() }),
            ]);
        },
    });
    const selectInspection = useCallback(
        (inspectionId: string) => setSelection({ inspectionId }),
        [],
    );

    return {
        ...detail,
        activeInspectionId,
        selectInspection,
        createMutation,
        createdInspection: createMutation.data as CrystalInspectionStatus | undefined,
    };
}
