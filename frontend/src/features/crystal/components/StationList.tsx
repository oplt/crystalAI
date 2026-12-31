import { Factory, Pencil, Trash2 } from "lucide-react";
import type { CrystalStation } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { crystalErrorPresentation } from "../utils";

function statusVariant(status: string): "success" | "destructive" | "warning" | "outline" {
    if (status === "active") return "success";
    if (status === "error") return "destructive";
    if (status === "maintenance") return "warning";
    return "outline";
}

type StationListSectionProps = {
    stations: readonly CrystalStation[];
    loading: boolean;
    error: unknown;
    onRetry: () => void;
    onEdit: (station: CrystalStation) => void;
    onDelete: (station: CrystalStation) => void;
};

export function StationListSection({
    stations,
    loading,
    error,
    onRetry,
    onEdit,
    onDelete,
}: StationListSectionProps) {
    const presentation = crystalErrorPresentation(
        error,
        "Stations unavailable",
        "Could not load stations for this project.",
    );
    return (
        <QueryBoundary
            isLoading={loading}
            isError={Boolean(error)}
            error={error}
            errorTitle={presentation.title}
            errorDescription={presentation.description}
            onRetry={onRetry}
            loadingFallback={<LoadingState label="Loading stations" />}
        >
            {stations.length ? (
                <div className="overflow-x-auto rounded-md border border-border bg-card px-3">
                    <table className="w-full table-fixed text-left text-sm">
                        <thead>
                            <tr className="border-b border-border">
                                <th scope="col" className="w-[22%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Station name
                                </th>
                                <th scope="col" className="w-[18%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Location
                                </th>
                                <th scope="col" className="w-[14%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Status
                                </th>
                                <th scope="col" className="py-2.5 pr-3 font-medium text-muted-foreground">
                                    Description
                                </th>
                                <th scope="col" className="w-28 py-2.5 pl-2">
                                    <span className="sr-only">Actions</span>
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {stations.map((station) => (
                                <tr key={station.id} className="border-b border-border last:border-b-0">
                                    <td className="max-w-0 truncate py-2.5 pr-3 font-medium">
                                        <span className="flex min-w-0 items-center gap-1.5">
                                            <Factory
                                                className="size-4 shrink-0 text-muted-foreground"
                                                aria-hidden="true"
                                            />
                                            <span className="truncate">{station.name}</span>
                                        </span>
                                    </td>
                                    <td className="max-w-0 truncate py-2.5 pr-3 text-muted-foreground">
                                        {station.location || "—"}
                                    </td>
                                    <td className="py-2.5 pr-3">
                                        <Badge variant={statusVariant(station.status)}>{station.status}</Badge>
                                    </td>
                                    <td className="max-w-0 truncate py-2.5 pr-3 text-muted-foreground">
                                        {station.description || "—"}
                                    </td>
                                    <td className="py-2 pl-2">
                                        <div className="flex shrink-0 items-center justify-end gap-1">
                                            <Button
                                                type="button"
                                                variant="ghost"
                                                size="icon-sm"
                                                aria-label={`Edit ${station.name}`}
                                                title="Edit"
                                                onClick={() => onEdit(station)}
                                            >
                                                <Pencil aria-hidden="true" />
                                            </Button>
                                            <Button
                                                type="button"
                                                variant="ghost"
                                                size="icon-sm"
                                                aria-label={`Delete ${station.name}`}
                                                title="Delete"
                                                onClick={() => onDelete(station)}
                                            >
                                                <Trash2 aria-hidden="true" />
                                            </Button>
                                        </div>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            ) : (
                <EmptyState
                    icon={<Factory aria-hidden="true" />}
                    title="No stations configured"
                    description="Add a production checkpoint before assigning recipes or cameras."
                />
            )}
        </QueryBoundary>
    );
}

type DeleteStationDialogProps = {
    candidate?: CrystalStation | null;
    pending: boolean;
    error: unknown;
    onOpenChange: (open: boolean) => void;
    onConfirm: () => void;
};

export function DeleteStationDialog({
    candidate,
    pending,
    error,
    onOpenChange,
    onConfirm,
}: DeleteStationDialogProps) {
    return (
        <AlertDialog open={Boolean(candidate)} onOpenChange={onOpenChange}>
            <AlertDialogContent>
                <AlertDialogTitle>Delete {candidate?.name}?</AlertDialogTitle>
                <AlertDialogDescription>
                    This removes the inspection station. Cameras assigned to it may need to be reassigned.
                </AlertDialogDescription>
                {error ? (
                    <p role="alert" className="text-sm text-destructive-deep">
                        The station could not be deleted. Try again.
                    </p>
                ) : null}
                <div className="flex justify-end gap-2">
                    <AlertDialogClose render={<Button type="button" variant="outline" />}>Cancel</AlertDialogClose>
                    <AlertDialogClose
                        render={
                            <Button type="button" variant="destructive" disabled={pending} onClick={onConfirm}>
                                Delete station
                            </Button>
                        }
                    />
                </div>
            </AlertDialogContent>
        </AlertDialog>
    );
}
