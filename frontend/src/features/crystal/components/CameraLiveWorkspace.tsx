import type { CrystalCamera, CrystalCameraHealth } from "@/api/crystal";
import { LoadingState } from "@/components/Feedback";
import { Stack } from "@/components/PageLayout";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { WorkspaceSplit } from "@/components/ui/WorkspaceSplit";
import { crystalErrorPresentation } from "../utils";
import { CameraFrameInspection } from "./CameraFrameInspection";
import { CameraHealthPanel } from "./CameraHealthPanel";
import { CameraPreview } from "./CameraPreview";
import { CameraRuntimeResultPanel } from "./CameraRuntimeResultPanel";

type CameraLiveWorkspaceProps = {
    camera: CrystalCamera;
    health?: CrystalCameraHealth;
    healthLoading: boolean;
    healthError: unknown;
    onRetryHealth: () => void;
};

export function CameraLiveWorkspace({
    camera,
    health,
    healthLoading,
    healthError,
    onRetryHealth,
}: CameraLiveWorkspaceProps) {
    const presentation = crystalErrorPresentation(
        healthError,
        "Camera health unavailable",
        "Runtime health could not be loaded.",
    );
    const result = health?.latest_result;
    return (
        <WorkspaceSplit
            main={
                <Stack gap="md">
                    <CameraPreview camera={camera} result={health?.preview_matches_result === false ? null : result} />
                    <CameraFrameInspection camera={camera} />
                </Stack>
            }
            side={
                <Stack gap="md">
                    <QueryBoundary
                        isLoading={healthLoading}
                        isError={Boolean(healthError)}
                        error={healthError}
                        errorTitle={presentation.title}
                        errorDescription={presentation.description}
                        onRetry={onRetryHealth}
                        loadingFallback={<LoadingState label="Loading camera health" />}
                    >
                        <CameraHealthPanel camera={camera} health={health} />
                    </QueryBoundary>
                    <CameraRuntimeResultPanel result={result} frameNumber={health?.latest_frame_number} />
                </Stack>
            }
        />
    );
}
