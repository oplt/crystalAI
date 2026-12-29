import type { FormEvent } from "react";
import { Camera } from "lucide-react";
import type { CrystalCamera, CrystalStation } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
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
            <SectionCard
                descriptionAsTooltip
                title={editing ? "Edit camera" : "Add camera"}
                description="Camera sources are consumed by the standalone Crystal runtime."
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
            </SectionCard>
        </QueryBoundary>
    );
}

type CameraListSectionProps = {
    cameras: readonly CrystalCamera[];
    loading: boolean;
    error: unknown;
    onRetry: () => void;
    onEdit: (camera: CrystalCamera) => void;
    onDelete: (camera: CrystalCamera) => void;
};

export function CameraListSection({ cameras, loading, error, onRetry, onEdit, onDelete }: CameraListSectionProps) {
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
                <ResponsiveCardGrid columns={2}>
                    {cameras.map((camera) => (
                        <CameraCard key={camera.id} camera={camera} onEdit={onEdit} onDelete={onDelete} />
                    ))}
                </ResponsiveCardGrid>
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
