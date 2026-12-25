import { useId, useState } from "react";
import { ErrorState } from "@/components/Feedback";
import type { RuntimeDetection } from "@/lib/generated/types";
import { cn } from "@/lib/utils";
import { detectionBoxGeometry } from "./detectionGeometry";

function detectionLabel(detection: RuntimeDetection): string {
    return detection.label ?? detection.class_name ?? `Class ${detection.class_id}`;
}

function detectionSummary(count: number): string {
    return `Detection visualization with ${count} detection${count === 1 ? "" : "s"}`;
}

type DetectionOverlayProps = {
    imageUrl: string;
    alt: string;
    detections: readonly RuntimeDetection[];
    imageWidth?: number;
    imageHeight?: number;
    className?: string;
};

export function DetectionOverlay({
    imageUrl,
    alt,
    detections,
    imageWidth,
    imageHeight,
    className,
}: DetectionOverlayProps) {
    const [loadedImage, setLoadedImage] = useState<{ url: string; width: number; height: number } | null>(null);
    const [failedImageUrl, setFailedImageUrl] = useState<string | null>(null);
    const descriptionId = useId();
    const loadedSize = loadedImage?.url === imageUrl ? loadedImage : null;
    const loadFailed = failedImageUrl === imageUrl;
    const naturalWidth = imageWidth ?? loadedSize?.width;
    const naturalHeight = imageHeight ?? loadedSize?.height;
    const boxes =
        naturalWidth && naturalHeight
            ? detections.map((detection) => ({
                  detection,
                  geometry: detectionBoxGeometry(detection.bbox, naturalWidth, naturalHeight),
              }))
            : [];

    if (loadFailed) {
        return (
            <ErrorState
                title="Image preview unavailable"
                description={`${alt} could not be loaded. The detection overlay is unavailable.`}
                className={className}
            />
        );
    }
    const summary = detectionSummary(detections.length);
    return (
        <div
            className={cn(
                "relative mx-auto w-fit max-w-full overflow-hidden rounded-md border border-border bg-muted",
                className,
            )}
        >
            <img
                src={imageUrl}
                alt={alt}
                aria-describedby={descriptionId}
                className="block h-auto max-h-[70vh] w-auto max-w-full"
                onLoad={(event) => {
                    if (imageWidth && imageHeight) return;
                    const image = event.currentTarget;
                    setLoadedImage({ url: imageUrl, width: image.naturalWidth, height: image.naturalHeight });
                }}
                onError={() => setFailedImageUrl(imageUrl)}
            />
            <span id={descriptionId} className="sr-only">
                {summary}
            </span>
            <div className="pointer-events-none absolute inset-0" aria-hidden="true">
                {boxes.map(({ detection, geometry }, index) =>
                    geometry ? (
                        <div
                            key={`${detection.class_id}-${index}`}
                            data-testid="detection-box"
                            className="absolute border-2 border-chart-4 bg-chart-4/10"
                            style={{
                                left: `${geometry.left}%`,
                                top: `${geometry.top}%`,
                                width: `${geometry.width}%`,
                                height: `${geometry.height}%`,
                            }}
                        >
                            <span className="absolute left-0 top-0 max-w-full truncate bg-card px-1 text-xs/4 text-foreground">
                                {detectionLabel(detection)}
                            </span>
                        </div>
                    ) : null,
                )}
            </div>
        </div>
    );
}
