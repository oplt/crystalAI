import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DetectionOverlay } from "./DetectionOverlay";
import { detectionBoxGeometry } from "./detectionGeometry";

describe("detectionBoxGeometry", () => {
    it("scales original-image pixels independently on both axes", () => {
        expect(detectionBoxGeometry([20, 10, 120, 60], 200, 100)).toEqual({
            left: 10,
            top: 10,
            width: 50,
            height: 50,
        });
    });

    it("clamps boxes to the image and rejects invalid geometry", () => {
        expect(detectionBoxGeometry([-20, -10, 250, 120], 200, 100)).toEqual({
            left: 0,
            top: 0,
            width: 100,
            height: 100,
        });
        expect(detectionBoxGeometry([1, 2, 3], 200, 100)).toBeNull();
        expect(detectionBoxGeometry([1, 2, 3, 4], 0, 100)).toBeNull();
    });
});

describe("DetectionOverlay", () => {
    it("announces the evidence image and detection count while scaling boxes", () => {
        render(
            <DetectionOverlay
                imageUrl="evidence.png"
                alt="Uploaded inspection evidence"
                imageWidth={200}
                imageHeight={100}
                detections={[{ class_id: 0, class_name: "Scratch", confidence: 0.94, bbox: [20, 10, 120, 60] }]}
            />,
        );

        expect(screen.getByRole("img", { name: "Uploaded inspection evidence" })).toBeInTheDocument();
        expect(screen.getByText("Detection visualization with 1 detection")).toBeInTheDocument();
        expect(screen.getByTestId("detection-box")).toHaveStyle({
            left: "10%",
            top: "10%",
            width: "50%",
            height: "50%",
        });
        expect(screen.getByText("Scratch")).toBeInTheDocument();
    });

    it("shows a useful fallback when the evidence image cannot be loaded", () => {
        render(<DetectionOverlay imageUrl="missing.png" alt="Uploaded inspection evidence" detections={[]} />);

        fireEvent.error(screen.getByRole("img", { name: "Uploaded inspection evidence" }));

        expect(screen.getByRole("alert")).toHaveTextContent("Image preview unavailable");
        expect(screen.getByRole("alert")).toHaveTextContent("Uploaded inspection evidence");
        expect(screen.queryByRole("img")).not.toBeInTheDocument();
    });
});
