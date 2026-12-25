import { ArrowLeft, Camera } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { ROUTES } from "@/lib/routePaths";
import { CameraLiveWorkspace } from "../components/CameraLiveWorkspace";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { useCrystalCamera, useCrystalCameraHealth } from "../hooks/useCrystalCameras";
import { crystalErrorPresentation } from "../utils";

export default function CrystalCameraInspectionPage() {
    const { cameraId = "" } = useParams<{ cameraId: string }>();
    const cameraQuery = useCrystalCamera(cameraId);
    const camera = cameraQuery.data;
    const healthQuery = useCrystalCameraHealth(camera?.project_id, cameraId, Boolean(camera), camera?.status);
    const cameraError = crystalErrorPresentation(
        cameraQuery.error,
        "Camera unavailable",
        "The camera could not be loaded for this account.",
    );

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title={camera ? `Live inspection: ${camera.name}` : "Live camera inspection"}
                    description={
                        camera
                            ? `${camera.source_type.toUpperCase()} source at station ${camera.station_id}.`
                            : "Load a camera to inspect its runtime health and latest snapshot."
                    }
                    icon={<Camera aria-hidden="true" />}
                    primaryAction={
                        <Button render={<Link to={ROUTES.crystalCameras} />} nativeButton={false} type="button">
                            <ArrowLeft aria-hidden="true" />
                            Back to cameras
                        </Button>
                    }
                />
                <QueryBoundary
                    isLoading={cameraQuery.isLoading}
                    isError={cameraQuery.isError}
                    error={cameraQuery.error}
                    errorTitle={cameraError.title}
                    errorDescription={cameraError.description}
                    onRetry={() => void cameraQuery.refetch()}
                    loadingFallback={<LoadingState label="Loading camera" />}
                >
                    {camera ? (
                        <CameraLiveWorkspace
                            camera={camera}
                            health={healthQuery.data}
                            healthLoading={healthQuery.isLoading}
                            healthError={healthQuery.error}
                            onRetryHealth={() => void healthQuery.refetch()}
                        />
                    ) : (
                        <EmptyState
                            icon={<Camera aria-hidden="true" />}
                            title="Camera not found"
                            description="Return to camera management and select an available camera."
                        />
                    )}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
