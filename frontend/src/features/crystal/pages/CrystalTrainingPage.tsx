import { GraduationCap } from "lucide-react";
import { ResourcePage, UnavailableOperation } from "../configuration/ResourceView";

export default function CrystalTrainingPage() {
    return (
        <ResourcePage
            title="Model training"
            description="Training is not available in this release."
            icon={GraduationCap}
        >
            <UnavailableOperation
                title="Training unavailable"
                label="Start training"
                explanation="Local training and external package export are disabled until phase 0.3 is complete. No trainer is implemented. Import and validate an independently trained ONNX model through the Models page."
            />
        </ResourcePage>
    );
}
