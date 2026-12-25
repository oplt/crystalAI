export type DetectionBoxGeometry = { left: number; top: number; width: number; height: number };

function clamp(value: number, minimum: number, maximum: number): number {
    return Math.min(maximum, Math.max(minimum, value));
}

/** Convert original-image xyxy pixels to percentages of the rendered image. */
export function detectionBoxGeometry(
    bbox: readonly number[],
    imageWidth: number,
    imageHeight: number,
): DetectionBoxGeometry | null {
    if (
        bbox.length !== 4 ||
        !bbox.every(Number.isFinite) ||
        !Number.isFinite(imageWidth) ||
        !Number.isFinite(imageHeight) ||
        imageWidth <= 0 ||
        imageHeight <= 0
    ) {
        return null;
    }
    const x1 = clamp(Math.min(bbox[0], bbox[2]), 0, imageWidth);
    const y1 = clamp(Math.min(bbox[1], bbox[3]), 0, imageHeight);
    const x2 = clamp(Math.max(bbox[0], bbox[2]), 0, imageWidth);
    const y2 = clamp(Math.max(bbox[1], bbox[3]), 0, imageHeight);
    return {
        left: (x1 / imageWidth) * 100,
        top: (y1 / imageHeight) * 100,
        width: ((x2 - x1) / imageWidth) * 100,
        height: ((y2 - y1) / imageHeight) * 100,
    };
}
