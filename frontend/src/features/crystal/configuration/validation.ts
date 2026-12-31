import { z } from "zod";
import { validateInspectionImage } from "../components/imageValidation";
import { MODEL_TASK_VALUES } from "../modelUtils";

export const imageSchema = z.object({
    file: z
        .instanceof(File)
        .refine(
            (file) => !validateInspectionImage(file),
            "Choose a valid PNG, JPEG, BMP or WebP image (up to 100 MB).",
        ),
});

export const resourceSchema = z.object({
    name: z.string().trim().min(1, "Name is required.").max(128),
    description: z.string().trim().max(2000),
});
export const modelSchema = z.object({
    name: z.string().trim().min(1, "Name is required.").max(128),
    task_type: z.enum(MODEL_TASK_VALUES),
    description: z.string().trim().max(2000).optional(),
});
export const versionTag = z.string().trim().min(1, "Version is required.").max(64);
export const recordId = z.string().min(1, "Choose a record.").max(36);
