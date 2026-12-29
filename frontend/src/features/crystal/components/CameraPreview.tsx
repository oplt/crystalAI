import { Camera } from "lucide-react";
import type { CrystalCamera, CrystalRuntimeEventResult } from "@/api/crystal";
import { EmptyState, ErrorState, LoadingState } from "@/components/Feedback";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { useCrystalCameraPreview } from "../hooks/useCrystalCameras";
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
    if (!hasPublishedPreview && !hasData) {
        return (
            <EmptyState
                icon={<Camera aria-hidden="true" />}
                title="No camera snapshot yet"
                description="Start the standalone runtime with preview publishing enabled to capture the first JPEG."
            />
        );
    }
    if (isLoading) return <LoadingState label="Loading camera snapshot" />;
    if (error) return <PreviewError error={error} onRetry={onRetry} />;
    if (!imageUrl) return <LoadingState label="Preparing camera snapshot" />;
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

type CameraPreviewProps = {
    camera: CrystalCamera;
    result?: CrystalRuntimeEventResult | null;
};

export function CameraPreview({ camera, result }: CameraPreviewProps) {
    const hasPublishedPreview = Boolean(camera.preview_updated_at);
    const previewQuery = useCrystalCameraPreview(camera.id, camera.preview_updated_at);
    const imageUrl = useObjectUrl(previewQuery.data);

    return (
        <SectionCard
            descriptionAsTooltip
            title="Live camera preview"
            description="The latest authenticated JPEG snapshot with detections from its persisted runtime result."
            action={
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => void previewQuery.refetch()}
                    disabled={previewQuery.isFetching}
                >
                    Refresh preview
                </Button>
            }
        >
            <PreviewContent
                camera={camera}
                result={result}
                imageUrl={imageUrl}
                hasPublishedPreview={hasPublishedPreview}
                hasData={Boolean(previewQuery.data)}
                isLoading={previewQuery.isLoading}
                error={previewQuery.error}
                onRetry={() => void previewQuery.refetch()}
            />
        </SectionCard>
    );
}
