import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Camera } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import type { CrystalCamera } from "@/api/crystalCameras";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { WorkspaceSplit } from "@/components/ui/WorkspaceSplit";
import { queryKeys } from "@/lib/queryKeys";
import { emptyCameraDraft, parseCameraSource, cameraDraftFromCamera, type CameraFormDraft } from "../cameraUtils";
import { useCameraStations, useCrystalCameras } from "../hooks/useCrystalCameras";
import { CameraFormSection, CameraListSection, DeleteCameraDialog } from "../components/CameraManagementSections";
import { crystalErrorPresentation } from "../utils";

export default function CrystalCamerasPage() {
    const queryClient = useQueryClient();
    const cameras = useCrystalCameras();
    const stations = useCameraStations();

    const [draft, setDraft] = useState<CameraFormDraft>(emptyCameraDraft());
    const [editingId, setEditingId] = useState<string | null>(null);
    const [deleteCandidate, setDeleteCandidate] = useState<CrystalCamera | null>(null);
    const [formError, setFormError] = useState<string | null>(null);

    const invalidateCameras = () => queryClient.invalidateQueries({ queryKey: queryKeys.crystal.camerasAll });

    const createMutation = useMutation({
        mutationFn: crystalApi.createCamera,
        onSuccess: () => {
            invalidateCameras();
            setDraft(emptyCameraDraft());
            setFormError(null);
        },
        onError: (error) => {
            const presentation = crystalErrorPresentation(error, "Could not create camera", "Try again.");
            setFormError(presentation.description);
        },
    });

    const updateMutation = useMutation({
        mutationFn: ({ id, payload }: { id: string; payload: Parameters<typeof crystalApi.updateCamera>[1] }) =>
            crystalApi.updateCamera(id, payload),
        onSuccess: () => {
            invalidateCameras();
            setEditingId(null);
            setDraft(emptyCameraDraft());
            setFormError(null);
        },
        onError: (error) => {
            const presentation = crystalErrorPresentation(error, "Could not update camera", "Try again.");
            setFormError(presentation.description);
        },
    });

    const deleteMutation = useMutation({
        mutationFn: crystalApi.deleteCamera,
        onSuccess: () => {
            invalidateCameras();
            setDeleteCandidate(null);
        },
    });

    function handleSubmit(event: FormEvent) {
        event.preventDefault();
        setFormError(null);
        try {
            const sourceConfig = parseCameraSource(draft.sourceType, draft);
            const payload = {
                name: draft.name.trim(),
                station_id: draft.stationId,
                source_type: draft.sourceType,
                source_config: sourceConfig,
            };
            if (editingId) {
                updateMutation.mutate({ id: editingId, payload });
            } else {
                createMutation.mutate(payload);
            }
        } catch (error) {
            setFormError(error instanceof Error ? error.message : "Invalid camera configuration.");
        }
    }

    function handleEdit(camera: CrystalCamera) {
        setEditingId(camera.id);
        setDraft(cameraDraftFromCamera(camera));
        setFormError(null);
        window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function handleCancelEdit() {
        setEditingId(null);
        setDraft(emptyCameraDraft());
        setFormError(null);
    }

    const pending = createMutation.isPending || updateMutation.isPending;

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <PageHeader
                    title="Cameras"
                    description="Configure camera sources for inspection. Supports MP4 recordings, USB cameras, and RTSP streams."
                    icon={<Camera aria-hidden="true" />}
                />

                <WorkspaceSplit
                    ratio="6-6"
                    sideFrom="lg"
                    main={
                        <CameraFormSection
                            editing={Boolean(editingId)}
                            stations={stations.data}
                            stationsLoading={stations.isLoading}
                            stationsError={stations.error}
                            onRetryStations={() => void stations.refetch()}
                            draft={draft}
                            onDraftChange={setDraft}
                            onSubmit={handleSubmit}
                            onCancel={editingId ? handleCancelEdit : undefined}
                            pending={pending}
                            error={formError}
                        />
                    }
                    side={
                        <CameraListSection
                            cameras={cameras.data ?? []}
                            loading={cameras.isLoading}
                            error={cameras.error}
                            onRetry={() => void cameras.refetch()}
                            onEdit={handleEdit}
                            onDelete={setDeleteCandidate}
                        />
                    }
                />

                <DeleteCameraDialog
                    candidate={deleteCandidate}
                    pending={deleteMutation.isPending}
                    error={deleteMutation.error}
                    onOpenChange={(open) => !open && setDeleteCandidate(null)}
                    onConfirm={() => deleteCandidate && deleteMutation.mutate(deleteCandidate.id)}
                />
            </Stack>
        </PageShell>
    );
}
