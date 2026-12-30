import { useState } from "react";
import { z } from "zod";
import { crystalApi, type CrystalDatasetVersion } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";

const licenseMetadata = z
    .string()
    .max(16384)
    .default("{}")
    .refine((value) => {
        try {
            const parsed: unknown = JSON.parse(value);
            return Boolean(parsed) && typeof parsed === "object" && !Array.isArray(parsed);
        } catch {
            return false;
        }
    }, "License metadata must be a JSON object.");
const schema = z.object({
    file: z.custom<File>((value) => value instanceof File && value.size > 0, "Choose a ZIP archive."),
    source_format: z.enum(["mvtec", "visa", "mot", "coco", "yolo", "classification", "segmentation"]),
    version: z.string().trim().min(1).max(64),
    license_metadata: licenseMetadata,
});

export function NativeDatasetImport({
    datasetId,
    onSuccess,
}: {
    datasetId: string;
    onSuccess?: (version: CrystalDatasetVersion) => void;
}) {
    const [format, setFormat] = useState("mvtec");
    const [versionName, setVersionName] = useState("");
    return (
        <OperationForm
            schema={schema}
            mutationFn={(input) => crystalApi.importNativeDataset(datasetId, input)}
            invalidate={[queryKeys.crystal.datasetVersions(datasetId)]}
            label="Import dataset version"
            onSuccess={onSuccess}
        >
            <RecordSelect
                name="source_format"
                label="Source format"
                value={format}
                onChange={(event) => setFormat(event.target.value)}
                required
                options={[
                    { id: "mvtec", name: "MVTec anomaly folders" },
                    { id: "visa", name: "VisA official split CSV" },
                    { id: "mot", name: "MOTChallenge sequences" },
                    { id: "coco", name: "COCO detection" },
                    { id: "yolo", name: "YOLO detection" },
                    { id: "classification", name: "Classification class folders" },
                    { id: "segmentation", name: "Binary segmentation image/mask pairs" },
                ]}
            />
            <TextField
                name="version"
                label="Imported version"
                value={versionName}
                onChange={(event) => setVersionName(event.target.value)}
                required
                maxLength={64}
            />
            <TextField name="file" label="Dataset ZIP archive" type="file" accept=".zip" required />
            <div className="space-y-2 text-sm">
                <p className="font-medium">Expected ZIP structure</p>
                <p className="text-muted-foreground">Place source folders at the ZIP root.</p>
                <pre className="overflow-x-auto rounded-sm bg-muted p-3 text-sm">
                    {
                        {
                            mvtec: "train/good/*.png\ntest/good/*.png\ntest/<defect>/*.png\nground_truth/<defect>/*_mask.png",
                            visa: "split_csv/1cls.csv\n<category>/Data/Images/*.JPG\n<category>/Data/Masks/*.png",
                            mot: "<sequence>/\n  seqinfo.ini\n  img1/000001.jpg\n  gt/gt.txt",
                            coco: "train/_annotations.coco.json\ntrain/*.jpg\nvalid/_annotations.coco.json\nvalid/*.jpg\ntest/_annotations.coco.json\ntest/*.jpg",
                            yolo: "data.yaml\nimages/train/*.jpg\nlabels/train/*.txt\nimages/val/*.jpg\nlabels/val/*.txt\nimages/test/*.jpg\nlabels/test/*.txt",
                            classification: "train/<class>/*.png\nval/<class>/*.png\ntest/<class>/*.png",
                            segmentation:
                                "train/images/*.png\ntrain/masks/<matching-stem>.png\nval/images/*.png\nval/masks/<matching-stem>.png\ntest/images/*.png\ntest/masks/<matching-stem>.png\nMasks: binary grayscale (0, 1 or 255), same size as image.",
                        }[format]
                    }
                </pre>
            </div>
            <details className="rounded-sm border border-border p-3">
                <summary className="cursor-pointer text-sm font-medium">Advanced options</summary>
                <div className="pt-4">
                    <TextField
                        name="license_metadata"
                        label="License metadata (JSON)"
                        defaultValue="{}"
                        maxLength={16384}
                    />
                </div>
            </details>
            <div className="space-y-2 rounded-sm border border-border p-4 text-sm" aria-label="Import review">
                <p className="font-medium">Review import</p>
                <p>
                    {
                        {
                            mvtec: "MVTec anomaly dataset",
                            visa: "VisA anomaly dataset",
                            mot: "MOTChallenge tracking dataset",
                            coco: "COCO object detection dataset",
                            yolo: "YOLO object detection dataset",
                            classification: "Image classification dataset",
                            segmentation: "Binary semantic segmentation dataset",
                        }[format]
                    }
                    {versionName.trim() ? ` → ${versionName.trim()}` : ""}
                </p>
                <p>
                    Official test partitions are preserved. Import creates an immutable version with managed images and
                    masks, where provided by the source.
                </p>
                <p className="text-muted-foreground">
                    The version is initially unpublished. Review its split counts and publish it when ready. Existing
                    editable images and classes are unchanged.
                </p>
            </div>
        </OperationForm>
    );
}
