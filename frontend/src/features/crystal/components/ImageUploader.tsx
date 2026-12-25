import { useState } from "react";
import { FilePreview, FileUploader } from "@/components/ui/FileUploader";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import { MAX_INSPECTION_IMAGE_BYTES, validateInspectionImage } from "./imageValidation";

type ImageUploaderProps = {
    file: File | null;
    onFileChange: (file: File | null) => void;
    disabled?: boolean;
    error?: string | null;
};

export function ImageUploader({ file, onFileChange, disabled = false, error }: ImageUploaderProps) {
    const [validationError, setValidationError] = useState<string | null>(null);
    const message = error ?? validationError;
    return (
        <FieldGroup>
            <Field data-invalid={message ? true : undefined} data-disabled={disabled || undefined}>
                <FieldLabel htmlFor="crystal-inspection-image">Inspection image</FieldLabel>
                <FileUploader
                    files={file ? [file] : []}
                    onFilesChange={(files) => {
                        const next = files[0] ?? null;
                        const validation = next ? validateInspectionImage(next) : null;
                        setValidationError(validation);
                        if (!validation) onFileChange(next);
                    }}
                    accept=".png,.jpg,.jpeg,.bmp,.webp,image/png,image/jpeg,image/bmp,image/webp"
                    maxSizeBytes={MAX_INSPECTION_IMAGE_BYTES}
                    disabled={disabled}
                    inputId="crystal-inspection-image"
                    inputAriaLabel="Inspection image file"
                />
                {file && !validationError ? (
                    <FilePreview file={file} className="max-h-64 w-full rounded-md object-contain" />
                ) : null}
                {message ? (
                    <p role="alert" className="text-sm/5 text-destructive-deep">
                        {message}
                    </p>
                ) : null}
                <FieldDescription>PNG, JPEG, BMP, or WebP. Maximum size: 100 MB.</FieldDescription>
            </Field>
        </FieldGroup>
    );
}
