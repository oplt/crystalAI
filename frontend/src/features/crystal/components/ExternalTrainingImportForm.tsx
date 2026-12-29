import { z } from "zod";
import { crystalApi, type CrystalTrainingJob, type CrystalTrainingJobImportInput } from "@/api/crystal";
import { queryKeys } from "@/lib/queryKeys";
import { Field, FieldLabel } from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";
import { useId } from "react";
import { OperationForm, TextField } from "../configuration/OperationForm";

const metric = z.coerce.number().min(0).max(1);
const fields = z.object({
    file: z.instanceof(File).refine((file) => file.size > 0, "Choose a model artifact."),
    datasetChecksum: z.string().regex(/^[0-9a-f]{64}$/, "Use the published dataset checksum."),
    modelName: z.string().trim().max(128).optional(),
    version: z.string().trim().max(64).optional(),
});
const detectionSchema = fields
    .extend({ map50: metric, map50_95: metric, precision: metric, recall: metric })
    .transform(({ map50, map50_95, precision, recall, ...rest }) => ({
        ...rest,
        evaluation: { map50, map50_95, precision, recall },
    }));
const metadataSchema = z
    .string()
    .min(1, "Paste metadata.json from the anomaly trainer.")
    .transform((value, ctx) => {
        try {
            const parsed: unknown = JSON.parse(value);
            if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
        } catch {
            /* Report malformed JSON as a field error. */
        }
        ctx.addIssue({ code: "custom", message: "Calibration metadata must be a JSON object." });
        return z.NEVER;
    });
const anomalySchema = fields
    .extend({ precision: metric, recall: metric, f1: metric, accuracy: metric, metadata: metadataSchema })
    .transform(({ precision, recall, f1, accuracy, ...rest }) => ({
        ...rest,
        evaluation: { precision, recall, f1, accuracy },
    }));

export function ExternalTrainingImportForm({ job, onSuccess }: { job: CrystalTrainingJob; onSuccess?: () => void }) {
    const anomaly = job.dataset_snapshot_json?.task_type === "anomaly";
    const metadataId = useId();
    const schema: z.ZodType<Omit<CrystalTrainingJobImportInput, "jobId">> = anomaly ? anomalySchema : detectionSchema;
    const metrics = anomaly
        ? [
              { name: "f1", label: "F1" },
              { name: "accuracy", label: "Accuracy" },
          ]
        : [
              { name: "map50", label: "mAP50" },
              { name: "map50_95", label: "mAP50–95" },
          ];
    return (
        <OperationForm
            schema={schema}
            mutationFn={(input) => crystalApi.importTrainingJob({ ...input, jobId: job.id })}
            invalidate={[queryKeys.crystal.training, queryKeys.crystal.modelsAll, queryKeys.crystal.modelAll]}
            label={`Import model for ${job.name}`}
            onSuccess={onSuccess}
        >
            <TextField name="file" label="ONNX model artifact" type="file" required accept=".onnx" />
            <p className="text-sm text-muted-foreground">
                Enter metrics measured on the held-out test split, each from 0 to 1. Imported evaluations are recorded
                as externally reported.
            </p>
            {metrics.map((item) => (
                <TextField key={item.name} {...item} type="number" step="any" min={0} max={1} required />
            ))}
            <TextField name="precision" label="Precision" type="number" step="any" min={0} max={1} required />
            <TextField name="recall" label="Recall" type="number" step="any" min={0} max={1} required />
            {anomaly ? (
                <Field>
                    <FieldLabel htmlFor={metadataId}>Calibration metadata JSON</FieldLabel>
                    <Textarea id={metadataId} name="metadata" required maxLength={32768} />
                    <p className="text-sm text-muted-foreground">
                        Paste the metadata.json produced by the anomaly trainer. It must match this job’s dataset
                        snapshot.
                    </p>
                </Field>
            ) : null}
            <details className="rounded-sm border border-border p-3">
                <summary className="cursor-pointer text-sm font-medium">Advanced options</summary>
                <div className="space-y-4 pt-4">
                    <TextField name="modelName" label="Model name" maxLength={128} />
                    <TextField name="version" label="Model version" maxLength={64} />
                    <TextField
                        name="datasetChecksum"
                        label="Dataset checksum"
                        required
                        defaultValue={job.dataset_checksum ?? ""}
                        readOnly={Boolean(job.dataset_checksum)}
                    />
                </div>
            </details>
        </OperationForm>
    );
}
