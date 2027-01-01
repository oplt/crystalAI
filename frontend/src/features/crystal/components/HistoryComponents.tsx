import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2, Loader2 } from "lucide-react";
import { toast } from "@/lib/toast";
import { crystalApi, type CrystalInspectionStatus } from "@/api/crystal";
import { RunStatusBadge } from "@/components/RunStatus";
import { Button } from "@/components/ui/button";
import { ReadOnlyTable, type ReadOnlyTableColumn } from "@/components/ui/ReadOnlyTable";
import { ROUTES } from "@/lib/routePaths";
import { queryKeys } from "@/lib/queryKeys";
import { InspectionDecisionBadge } from "./InspectionResult";
import { formatLatency } from "./inspectionMetrics";

const columns: readonly ReadOnlyTableColumn[] = [
    { key: "id", label: "Inspection" },
    { key: "model", label: "Model version" },
    { key: "execution", label: "Execution" },
    { key: "decision", label: "Decision" },
    { key: "created", label: "Created" },
    { key: "latency", label: "Inference" },
    { key: "actions", label: "Actions" },
];

function inspectionPath(inspectionId: string): string {
    return ROUTES.crystalInspection.replace(":inspectionId", encodeURIComponent(inspectionId));
}

function DeleteInspectionButton({ inspectionId }: { inspectionId: string }) {
    const queryClient = useQueryClient();
    const deleteMutation = useMutation({
        mutationFn: () => crystalApi.deleteInspection(inspectionId),
        onSuccess: () => {
            toast.success("Inspection deleted");
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.inspectionsAll });
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.inspectionHistoryAll });
        },
        onError: (error) => {
            toast.error(error instanceof Error ? error.message : "Failed to delete inspection");
        },
    });
    return (
        <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
                if (confirm("Delete this inspection? This cannot be undone.")) {
                    deleteMutation.mutate();
                }
            }}
            disabled={deleteMutation.isPending}
            title="Delete inspection"
            className="text-destructive hover:text-destructive"
        >
            {deleteMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <Trash2 className="size-4" />}
        </Button>
    );
}

export function HistoryTable({ items }: { items: readonly CrystalInspectionStatus[] }) {
    return (
        <ReadOnlyTable<CrystalInspectionStatus>
            ariaLabel="Inspection history"
            columns={columns}
            rows={items}
            renderCell={(item, column) => {
                if (column.key === "id") return <span className="font-mono text-xs">{item.id}</span>;
                if (column.key === "model") return item.model_version ?? item.model_version_id;
                if (column.key === "execution") return <RunStatusBadge status={item.status} />;
                if (column.key === "decision") return <InspectionDecisionBadge decision={item.decision} />;
                if (column.key === "created") return new Date(item.created_at).toLocaleString();
                if (column.key === "latency") return formatLatency(item.inference_latency_ms);
                if (column.key === "actions") {
                    return (
                        <div className="flex items-center gap-1">
                            <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                render={<Link to={inspectionPath(item.id)} />}
                                nativeButton={false}
                            >
                                Open
                            </Button>
                            <DeleteInspectionButton inspectionId={item.id} />
                        </div>
                    );
                }
                return null;
            }}
        />
    );
}
