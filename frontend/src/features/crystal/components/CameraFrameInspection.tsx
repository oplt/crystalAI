import { useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import type { CrystalCamera } from "@/api/crystal";
import { ErrorState } from "@/components/Feedback";
import { ActionBar, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { ROUTES } from "@/lib/routePaths";
import { useCrystalCameraStream } from "../hooks/useCrystalCameraStream";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { useCrystalInspectionWorkspace } from "../hooks/useCrystalInspections";
import { crystalErrorPresentation, newInspectionIdempotencyKey } from "../utils";
import { validateInspectionImage } from "./imageValidation";
import { ModelSelector } from "./ModelSelector";

export function CameraFrameInspection({ camera }: { camera: CrystalCamera }) {
    const navigate = useNavigate();
    const sourceKey = `${camera.source_type}:${JSON.stringify(camera.source_config_json)}`;
    const stream = useCrystalCameraStream(camera.id, camera.status !== "inactive", sourceKey);
    const models = useCrystalModels();
    const workspace = useCrystalInspectionWorkspace();
    const [versionId, setVersionId] = useState("");
    const [formError, setFormError] = useState<string | null>(null);
    const idempotencyKey = useRef(newInspectionIdempotencyKey());
    const isPending = workspace.createMutation.isPending;
    const canSubmit = Boolean(stream.frame && versionId) && !isPending;

    function submitInspection(event: FormEvent) {
        event.preventDefault();
        setFormError(null);
        const frame = stream.frame;
        if (!frame) {
            setFormError("Waiting for a camera frame before starting an inspection.");
            return;
        }
        const file = new File([frame], `camera-${camera.id}-frame.jpg`, { type: frame.type || "image/jpeg" });
        const imageError = validateInspectionImage(file);
        if (imageError) {
            setFormError(imageError);
            return;
        }
        if (!versionId) {
            setFormError("Select an approved model version.");
            return;
        }
        workspace.createMutation.mutate(
            { file, modelVersionId: versionId, rules: [], idempotencyKey: idempotencyKey.current },
            {
                onSuccess: (inspection) => {
                    idempotencyKey.current = newInspectionIdempotencyKey();
                    navigate(ROUTES.crystalInspection.replace(":inspectionId", encodeURIComponent(inspection.id)));
                },
            },
        );
    }

    const submissionError = formError
        ? formError
        : workspace.createMutation.error
          ? crystalErrorPresentation(
                workspace.createMutation.error,
                "Inspection could not be started",
                "The inspection could not be submitted.",
            ).description
          : null;

    return (
        <SectionCard
            descriptionAsTooltip
            title="Inspect current frame"
            description="Capture the latest camera frame and run it through an approved model. Rules are not applied."
        >
            <form onSubmit={submitInspection}>
                <Stack gap="md">
                    {stream.error ? (
                        <ErrorState
                            title="Camera frame unavailable"
                            description={
                                crystalErrorPresentation(
                                    stream.error,
                                    "Camera frame unavailable",
                                    "The live camera frame could not be loaded.",
                                ).description
                            }
                        />
                    ) : stream.frame ? (
                        <p className="text-sm text-muted-foreground">Latest camera frame ready to inspect.</p>
                    ) : (
                        <p className="text-sm text-muted-foreground">Waiting for a camera frame…</p>
                    )}
                    <ModelSelector
                        versions={models.approvedVersions}
                        value={versionId}
                        onChange={setVersionId}
                        disabled={isPending}
                        isLoading={models.isLoading}
                        error={models.error}
                    />
                    {submissionError ? <ErrorState title="Check the inspection" description={submissionError} /> : null}
                    <ActionBar align="end">
                        <Button type="submit" disabled={!canSubmit}>
                            {isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : null}
                            {isPending ? "Starting inspection…" : "Inspect frame"}
                        </Button>
                    </ActionBar>
                </Stack>
            </form>
        </SectionCard>
    );
}
