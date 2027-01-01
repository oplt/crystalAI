import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Camera, Play, Loader2 } from "lucide-react";
import { toast } from "@/lib/toast";
import { crystalApi } from "@/api/crystal";
import type { CrystalCamera, CrystalRuntimeEventResult } from "@/api/crystal";
import { EmptyState, ErrorState, LoadingState } from "@/components/Feedback";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import { useCrystalCameraHealth, useCrystalCameraPreview } from "../hooks/useCrystalCameras";
import { useCrystalCameraStream } from "../hooks/useCrystalCameraStream";
import { useObjectUrl } from "../hooks/useObjectUrl";
import { crystalErrorPresentation } from "../utils";
import { DetectionOverlay } from "./DetectionOverlay";

function PreviewError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
    if (error instanceof ApiError && error.status === 404) {
        return (
            <EmptyState
                icon={<Camera aria-hidden="true" />}
                title="No camera snapshot yet"
                description="The runtime has not published a preview for this camera."
            />
        );
    }
    const presentation = crystalErrorPresentation(
        error,
        "Camera preview unavailable",
        "The authenticated camera snapshot could not be loaded.",
    );
    return <ErrorState title={presentation.title} description={presentation.description} onRetry={onRetry} />;
}

function PreviewEmpty({ camera }: { camera: CrystalCamera }) {
    const description =
        camera.status === "inactive"
            ? "This camera is inactive. Enable it before starting live preview."
            : "Start live preview to view this camera without an inspection recipe.";
    return <EmptyState icon={<Camera aria-hidden="true" />} title="No camera snapshot yet" description={description} />;
}

function PreviewImage({
    camera,
    result,
    imageUrl,
}: {
    camera: CrystalCamera;
    result?: CrystalRuntimeEventResult | null;
    imageUrl: string;
}) {
    return (
        <DetectionOverlay
            imageUrl={imageUrl}
            alt={`Camera snapshot: ${camera.name}`}
            detections={result?.detections ?? []}
            imageWidth={result?.image_width}
            imageHeight={result?.image_height}
        />
    );
}

function PreviewContent({
    camera,
    result,
    imageUrl,
    hasPublishedPreview,
    hasData,
    isLoading,
    error,
    onRetry,
}: {
    camera: CrystalCamera;
    result?: CrystalRuntimeEventResult | null;
    imageUrl?: string;
    hasPublishedPreview: boolean;
    hasData: boolean;
    isLoading: boolean;
    error: unknown;
    onRetry: () => void;
}) {
    if (error && !imageUrl) return <PreviewError error={error} onRetry={onRetry} />;
    if (!hasPublishedPreview && !hasData) {
        return <PreviewEmpty camera={camera} />;
    }
    if (isLoading) return <LoadingState label="Loading camera snapshot" />;
    if (!imageUrl) return <LoadingState label="Preparing camera snapshot" />;
    const preview = <PreviewImage camera={camera} result={result} imageUrl={imageUrl} />;
    return error ? (
        <>
            <PreviewError error={error} onRetry={onRetry} />
            {preview}
        </>
    ) : (
        preview
    );
}

type CameraPreviewProps = {
    camera: CrystalCamera;
    result?: CrystalRuntimeEventResult | null;
};

export function CameraPreview({ camera, result }: CameraPreviewProps) {
    const [liveRequested, setLiveRequested] = useState(true);
    const liveEnabled = liveRequested && camera.status !== "inactive";
    const sourceKey = `${camera.source_type}:${JSON.stringify(camera.source_config_json)}`;
    const stream = useCrystalCameraStream(camera.id, liveEnabled, sourceKey);
    const previewQuery = useCrystalCameraPreview(camera.id, camera.preview_updated_at, !liveEnabled);
    const healthQuery = useCrystalCameraHealth(camera.id, true, camera.status);
    const queryClient = useQueryClient();
    const frame = liveEnabled ? stream.frame : previewQuery.data;
    const imageUrl = useObjectUrl(frame);
    const retry = () => (liveEnabled ? stream.retry() : void previewQuery.refetch());

    // Use health's latest_result for live overlay, fall back to prop result for snapshots
    const healthResult = healthQuery.data?.latest_result ?? null;
    const displayResult = liveEnabled ? healthResult : (result ?? healthResult);

    const startRuntime = useMutation({
        mutationFn: () => crystalApi.startCameraRuntime(camera.id),
        onSuccess: (data) => {
            toast.success(data.message || "Detection runtime started");
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.camerasAll });
            queryClient.invalidateQueries({
                queryKey: queryKeys.crystal.cameraHealth(camera.id),
            });
        },
        onError: (error) => {
            const message = error instanceof Error ? error.message : "Failed to start runtime";
            toast.error(message);
        },
    });

    const toggleLive = () => {
        if (!liveRequested) stream.retry();
        setLiveRequested((value) => !value);
    };

    return (
        <SectionCard
            descriptionAsTooltip
            title="Live camera preview"
            description="Saved cameras connect automatically while the app is open. Stopping this preview pauses viewing; background capture continues. Detection overlays are available on saved inspection snapshots."
            action={
                <CameraPreviewActions
                    inactive={camera.status === "inactive"}
                    runtimePending={startRuntime.isPending}
                    onStartRuntime={() => startRuntime.mutate()}
                    liveEnabled={liveEnabled}
                    onToggleLive={toggleLive}
                    previewFetching={previewQuery.isFetching}
                    onRefreshPreview={() => void previewQuery.refetch()}
                />
            }
        >
            <PreviewContent
                camera={camera}
                result={displayResult}
                imageUrl={imageUrl}
                hasPublishedPreview={liveEnabled || Boolean(camera.preview_updated_at)}
                hasData={Boolean(frame)}
                isLoading={liveEnabled ? stream.isLoading : previewQuery.isLoading}
                error={liveEnabled ? stream.error : previewQuery.error}
                onRetry={retry}
            />
        </SectionCard>
    );
}

function CameraPreviewActions({
    inactive,
    runtimePending,
    onStartRuntime,
    liveEnabled,
    onToggleLive,
    previewFetching,
    onRefreshPreview,
}: {
    inactive: boolean;
    runtimePending: boolean;
    onStartRuntime: () => void;
    liveEnabled: boolean;
    onToggleLive: () => void;
    previewFetching: boolean;
    onRefreshPreview: () => void;
}) {
    return (
        <div className="flex flex-wrap gap-2">
            <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={inactive || runtimePending}
                onClick={onStartRuntime}
                title="Start continuous inference runtime"
            >
                {runtimePending ? (
                    <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />
                ) : (
                    <Play aria-hidden="true" className="size-3.5" />
                )}
                {runtimePending ? "Starting…" : "Run detection"}
            </Button>
            <Button type="button" size="sm" variant="outline" disabled={inactive} onClick={onToggleLive}>
                {liveEnabled ? "Stop preview" : "Start live preview"}
            </Button>
            {!liveEnabled && (
                <Button type="button" size="sm" variant="outline" onClick={onRefreshPreview} disabled={previewFetching}>
                    Refresh preview
                </Button>
            )}
        </div>
    );
}
