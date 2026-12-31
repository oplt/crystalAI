import { useState, type FormEvent } from "react";
import { Camera } from "lucide-react";
import type { CrystalCamera, CrystalStation } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import type { CameraFormDraft } from "../cameraUtils";
import { crystalErrorPresentation } from "../utils";
import { CameraCard } from "./CameraCard";
import { CameraForm } from "./CameraForm";

type CameraFormSectionProps = {
    editing: boolean;
    stations?: readonly CrystalStation[];
    stationsLoading: boolean;
    stationsError: unknown;
    onRetryStations: () => void;
    draft: CameraFormDraft;
    onDraftChange: (draft: CameraFormDraft) => void;
    onSubmit: (event: FormEvent) => void;
    onCancel?: () => void;
    pending: boolean;
    error?: string | null;
};

export function CameraFormSection({
    editing,
    stations,
    stationsLoading,
    stationsError,
    onRetryStations,
    draft,
    onDraftChange,
    onSubmit,
    onCancel,
    pending,
    error,
}: CameraFormSectionProps) {
    const presentation = crystalErrorPresentation(
        stationsError,
        "Stations unavailable",
        "Could not load stations for this project.",
    );
    return (
        <QueryBoundary
            isLoading={stationsLoading}
            isError={Boolean(stationsError)}
            error={stationsError}
            errorTitle={presentation.title}
            errorDescription={presentation.description}
            onRetry={onRetryStations}
            loadingFallback={<LoadingState label="Loading stations" />}
        >
            <CameraForm
                draft={draft}
                stations={stations ?? []}
                onDraftChange={onDraftChange}
                onSubmit={onSubmit}
                onCancel={onCancel}
                submitLabel={editing ? "Save changes" : "Create camera"}
                pending={pending}
                error={error}
            />
        </QueryBoundary>
    );
}

type CameraFormDialogProps = CameraFormSectionProps & {
    open: boolean;
    onOpenChange: (open: boolean) => void;
};

export function CameraFormDialog({ open, onOpenChange, pending, editing, ...formProps }: CameraFormDialogProps) {
    return (
        <Dialog
            open={open}
            onOpenChange={(next) => {
                if (!next && pending) return;
                onOpenChange(next);
            }}
        >
            <DialogContent className="sm:max-w-xl">
                <DialogHeader>
                    <DialogTitle>{editing ? "Edit camera" : "Add camera"}</DialogTitle>
                    <DialogDescription>
                        Camera sources are consumed by the standalone Crystal runtime.
                    </DialogDescription>
                </DialogHeader>
                <CameraFormSection editing={editing} pending={pending} {...formProps} />
            </DialogContent>
        </Dialog>
    );
}

type CameraListSectionProps = {
    cameras: readonly CrystalCamera[];
    stations?: readonly CrystalStation[];
    loading: boolean;
    error: unknown;
    onRetry: () => void;
    onEdit: (camera: CrystalCamera) => void;
    onDelete: (camera: CrystalCamera) => void;
};

export function CameraListSection({
    cameras,
    stations,
    loading,
    error,
    onRetry,
    onEdit,
    onDelete,
}: CameraListSectionProps) {
    const [expandedId, setExpandedId] = useState<string | null>(null);
    const stationNames = new Map((stations ?? []).map((station) => [station.id, station.name]));
    const presentation = crystalErrorPresentation(
        error,
        "Cameras unavailable",
        "Could not load cameras for this project.",
    );
    return (
        <QueryBoundary
            isLoading={loading}
            isError={Boolean(error)}
            error={error}
            errorTitle={presentation.title}
            errorDescription={presentation.description}
            onRetry={onRetry}
            loadingFallback={<LoadingState label="Loading cameras" />}
        >
            {cameras.length ? (
                <div className="overflow-x-auto rounded-md border border-border bg-card px-3">
                    <table className="w-full table-fixed text-left text-sm">
                        <thead>
                            <tr className="border-b border-border">
                                <th scope="col" className="w-[22%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Camera name
                                </th>
                                <th scope="col" className="w-[18%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Station
                                </th>
                                <th scope="col" className="w-[12%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Source type
                                </th>
                                <th scope="col" className="py-2.5 pr-3 font-medium text-muted-foreground">
                                    Source path
                                </th>
                                <th scope="col" className="w-40 py-2.5 pl-2">
                                    <span className="sr-only">Actions</span>
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {cameras.map((camera) => (
                                <CameraCard
                                    key={camera.id}
                                    camera={camera}
                                    stationName={stationNames.get(camera.station_id)}
                                    expanded={expandedId === camera.id}
                                    onToggleLive={(target) =>
                                        setExpandedId((current) => (current === target.id ? null : target.id))
                                    }
                                    onEdit={onEdit}
                                    onDelete={onDelete}
                                />
                            ))}
                        </tbody>
                    </table>
                </div>
            ) : (
                <EmptyState
                    icon={<Camera aria-hidden="true" />}
                    title="No cameras configured"
                    description="Add a recorded video, USB camera, or RTSP stream for this project."
                />
            )}
        </QueryBoundary>
    );
}

type DeleteCameraDialogProps = {
    candidate?: CrystalCamera | null;
    pending: boolean;
    error: unknown;
    onOpenChange: (open: boolean) => void;
    onConfirm: () => void;
};

export function DeleteCameraDialog({ candidate, pending, error, onOpenChange, onConfirm }: DeleteCameraDialogProps) {
    return (
        <AlertDialog open={Boolean(candidate)} onOpenChange={onOpenChange}>
            <AlertDialogContent>
                <AlertDialogTitle>Delete {candidate?.name}?</AlertDialogTitle>
                <AlertDialogDescription>
                    This removes the camera configuration and its stored preview. Runtime inspection history is
                    retained.
                </AlertDialogDescription>
                {error ? (
                    <p role="alert" className="text-sm text-destructive-deep">
                        The camera could not be deleted. Try again.
                    </p>
                ) : null}
                <div className="flex justify-end gap-2">
                    <AlertDialogClose render={<Button type="button" variant="outline" />}>Cancel</AlertDialogClose>
                    <AlertDialogClose
                        render={
                            <Button type="button" variant="destructive" disabled={pending} onClick={onConfirm}>
                                Delete camera
                            </Button>
                        }
                    />
                </div>
            </AlertDialogContent>
        </AlertDialog>
    );
}
