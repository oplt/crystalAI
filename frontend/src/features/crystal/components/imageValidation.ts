export const MAX_INSPECTION_IMAGE_BYTES = 100 * 1024 * 1024;
const IMAGE_TYPES: Record<string, string> = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".bmp": "image/bmp",
    ".webp": "image/webp",
};

export function validateInspectionImage(file: File): string | null {
    const extension = `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`;
    const expectedType = IMAGE_TYPES[extension];
    if (!expectedType) return "Choose a PNG, JPEG, BMP, or WebP image.";
    if (!file.size) return "The selected image is empty.";
    if (file.size > MAX_INSPECTION_IMAGE_BYTES) return "The image exceeds the 100 MB limit.";
    const contentType = (file.type || expectedType).toLowerCase().replace("image/jpg", "image/jpeg");
    if (contentType !== expectedType && contentType !== "application/octet-stream") {
        return "The image content type does not match its file extension.";
    }
    return null;
}
