import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Camera, RefreshCw } from "lucide-react";
import {
    crystalApi,
    type CrystalCamera,
    type CrystalCameraCreateInput,
    type CrystalCameraUpdateInput,
} from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { queryKeys } from "@/lib/queryKeys";
import { CameraFormSection, CameraListSection, DeleteCameraDialog } from "../components/CameraManagementSections";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ProjectScope } from "../components/ProjectScope";
import { cameraDraftFromCamera, emptyCameraDraft, parseCameraSource, type CameraFormDraft } from "../cameraUtils";
import { useCameraStations, useCrystalCameras } from "../hooks/useCrystalCameras";
import { useCrystalProjects } from "../hooks/useCrystalProjects";
import { crystalErrorPresentation } from "../utils";

type CameraPayloadResult =
    { ok: true; create: CrystalCameraCreateInput; update: CrystalCameraUpdateInput } | { ok: false; error: string };

function buildCameraPayload(draft: CameraFormDraft, projectId: string): CameraPayloadResult {
    if (!projectId || !draft.name.trim() || !draft.stationId) {
        return { ok: false, error: "Select a project and station, and provide a camera name." };
    }
    try {
        const payload = {
            station_id: draft.stationId,
            name: draft.name.trim(),
            source_type: draft.sourceType,
            source_config: parseCameraSource(draft.sourceType, draft),
        };
        const update: CrystalCameraUpdateInput = payload;
        return { ok: true, create: { project_id: projectId, ...payload }, update };
    } catch (error) {
        return { ok: false, error: error instanceof Error ? error.message : "Check the camera source configuration." };
    }
}

function mutationMessage(error: unknown): string | null {
    if (!error) return null;
    return crystalErrorPresentation(error, "Camera could not be saved", "Check the camera configuration and try again.")
        .description;
}

export default function CrystalCamerasPage() {
    const { overviewQuery, projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const camerasQuery = useCrystalCameras(projectId);
    const stationsQuery = useCameraStations(projectId);
    const queryClient = useQueryClient();
    const [draft, setDraft] = useState<CameraFormDraft>(emptyCameraDraft);
    const [editingId, setEditingId] = useState<string | null>(null);
    const [deleteCandidate, setDeleteCandidate] = useState<CrystalCamera | null>(null);
    const [formError, setFormError] = useState<string | null>(null);
    const cameras = camerasQuery.data ?? [];

    async function invalidateCameraData(cameraId?: string) {
        const invalidations = [
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.camerasAll }),
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.cameraAll }),
        ];
        if (cameraId) {
            invalidations.push(
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.cameraHealth(projectId, cameraId) }),
                queryClient.invalidateQueries({ queryKey: queryKeys.crystal.cameraPreview(projectId, cameraId) }),
            );
        }
        await Promise.all(invalidations);
    }

    const createMutation = useMutation({
        mutationFn: (payload: CrystalCameraCreateInput) => crystalApi.createCamera(payload),
        onSuccess: async () => {
            setDraft(emptyCameraDraft());
            setFormError(null);
            await invalidateCameraData();
        },
    });
    const updateMutation = useMutation({
        mutationFn: ({ cameraId, payload }: { cameraId: string; payload: CrystalCameraUpdateInput }) =>
            crystalApi.updateCamera(cameraId, payload),
        onSuccess: async (_camera, { cameraId }) => {
            setEditingId(null);
            setDraft(emptyCameraDraft());
            await invalidateCameraData(cameraId);
        },
    });
    const deleteMutation = useMutation({
        mutationFn: (cameraId: string) => crystalApi.deleteCamera(cameraId),
        onSuccess: async (_result, cameraId) => {
            setDeleteCandidate(null);
            if (editingId === cameraId) {
                setEditingId(null);
                setDraft(emptyCameraDraft());
            }
            await invalidateCameraData(cameraId);
        },
    });

    const overviewError = crystalErrorPresentation(
        overviewQuery.error,
        "Crystal workspace unavailable",
        "Could not load accessible projects.",
    );
    const mutationError = createMutation.error ?? updateMutation.error;
    const submitError = formError ?? mutationMessage(mutationError);
    const pending = createMutation.isPending || updateMutation.isPending || deleteMutation.isPending;

    function resetForm() {
        setEditingId(null);
        setDraft(emptyCameraDraft());
        setFormError(null);
    }

    function changeProject(nextProjectId: string) {
        setSelectedProjectId(nextProjectId);
        resetForm();
        setDeleteCandidate(null);
    }

    function startEdit(camera: CrystalCamera) {
        setEditingId(camera.id);
        setDraft(cameraDraftFromCamera(camera));
        setFormError(null);
    }

    function submit(event: FormEvent) {
        event.preventDefault();
        setFormError(null);
        const result = buildCameraPayload(draft, projectId);
        if (!result.ok) {
            setFormError(result.error);
            return;
        }
        if (editingId) updateMutation.mutate({ cameraId: editingId, payload: result.update });
        else createMutation.mutate(result.create);
    }

    function confirmDelete() {
        if (deleteCandidate) deleteMutation.mutate(deleteCandidate.id);
    }

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title="Cameras"
                    description="Configure MP4, USB, and RTSP sources and inspect their live runtime health."
                    icon={<Camera aria-hidden="true" />}
                    primaryAction={
                        <Button
                            type="button"
                            variant="outline"
                            onClick={() => void camerasQuery.refetch()}
                            disabled={!projectId || camerasQuery.isFetching}
                        >
                            <RefreshCw aria-hidden="true" />
                            Refresh cameras
                        </Button>
                    }
                />
                <QueryBoundary
                    isLoading={overviewQuery.isLoading}
                    isError={overviewQuery.isError}
                    error={overviewQuery.error}
                    errorTitle={overviewError.title}
                    errorDescription={overviewError.description}
                    onRetry={() => void overviewQuery.refetch()}
                    loadingFallback={<LoadingState label="Loading Crystal workspace" />}
                >
                    {!projects.length ? (
                        <EmptyState
                            icon={<Camera aria-hidden="true" />}
                            title="No accessible projects"
                            description="Create or join a project before configuring a camera."
                        />
                    ) : (
                        <Stack gap="lg">
                            <ProjectScope
                                projects={projects}
                                projectId={selectedProjectId}
                                onProjectChange={changeProject}
                                disabled={pending}
                            />
                            <CameraFormSection
                                editing={Boolean(editingId)}
                                stations={stationsQuery.data}
                                stationsLoading={stationsQuery.isLoading}
                                stationsError={stationsQuery.error}
                                onRetryStations={() => void stationsQuery.refetch()}
                                draft={draft}
                                onDraftChange={setDraft}
                                onSubmit={submit}
                                onCancel={editingId ? resetForm : undefined}
                                pending={createMutation.isPending || updateMutation.isPending}
                                error={submitError}
                            />
                            <CameraListSection
                                cameras={cameras}
                                loading={camerasQuery.isLoading}
                                error={camerasQuery.error}
                                onRetry={() => void camerasQuery.refetch()}
                                onEdit={startEdit}
                                onDelete={setDeleteCandidate}
                            />
                        </Stack>
                    )}
                </QueryBoundary>
                <DeleteCameraDialog
                    candidate={deleteCandidate}
                    pending={deleteMutation.isPending}
                    error={deleteMutation.error}
                    onOpenChange={(open) => {
                        if (!open && !deleteMutation.isPending) setDeleteCandidate(null);
                    }}
                    onConfirm={confirmDelete}
                />
            </Stack>
        </PageShell>
    );
}
