import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { crystalApi, type CrystalTrainingJob } from "@/api/crystal";
import { Inline, PageHeader, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { DatasetActionDialog } from "../configuration/DatasetPresentation";
import { crystalErrorPresentation } from "../utils";
import { ExternalTrainingImportForm } from "./ExternalTrainingImportForm";
import { TrainingNotebookDownload, TrainingPackageDownload } from "./TrainingPackageDownload";
import { TrainingJobMetrics } from "./TrainingJobMetrics";
import { TrainingProgress, TrainingStatus } from "./TrainingJobList";
import { isTrainingJobActive, trainingProviderLabel, trainingTaskLabel } from "./trainingUtils";

function TrainingNextStep({ job, canWrite }: { job: CrystalTrainingJob; canWrite: boolean }) {
    const remoteId = job.portable_export_json.remote_id;
    const kaggleUrl =
        typeof remoteId === "string" && /^[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+$/.test(remoteId)
            ? `https://www.kaggle.com/code/${remoteId}`
            : null;
    if (job.status === "waiting_import" && ["external", "kaggle", "colab"].includes(job.provider))
        return (
            <SectionCard
                title={
                    job.provider === "kaggle"
                        ? "Finish Kaggle training and import the result"
                        : job.provider === "colab"
                          ? "Run the Colab notebook and import the result"
                          : "Train externally and import the result"
                }
            >
                <Stack gap="md">
                    <ol className="list-decimal space-y-2 pl-5 text-sm">
                        {job.provider === "kaggle" ? (
                            <>
                                <li>Open the private Kaggle kernel and wait for its CPU run to finish.</li>
                                <li>Download the ONNX model, evaluation.json and metadata.json from the kernel output.</li>
                            </>
                        ) : job.provider === "colab" ? (
                            <>
                                <li>Download the notebook and training package, then place the package at the notebook path.</li>
                                <li>Run the notebook with a CPU runtime and collect model.onnx, evaluation.json and metadata.json.</li>
                            </>
                        ) : (
                            <>
                                <li>Download the package containing this job’s immutable dataset snapshot and training configuration.</li>
                                <li>Run the included trainer in your external training environment.</li>
                            </>
                        )}
                        <li>
                            Import the ONNX model and held-out evaluation
                            {["anomaly", "classification", "semantic_segmentation"].includes(
                                String(job.dataset_snapshot_json?.task_type),
                            )
                                ? ", plus metadata.json for this task."
                                : "."}
                        </li>
                    </ol>
                    <Inline>
                        {job.provider === "colab" ? (
                            <TrainingNotebookDownload jobId={job.id} />
                        ) : null}
                        {job.provider !== "kaggle" && job.export_storage_key ? (
                            <TrainingPackageDownload jobId={job.id} label="Download training package" />
                        ) : (
                            job.provider !== "kaggle" ? (
                                <p className="text-sm text-muted-foreground">The training package is not available yet.</p>
                            ) : null
                        )}
                        {job.provider === "kaggle" && kaggleUrl ? (
                            <a className="content-link" href={kaggleUrl} target="_blank" rel="noreferrer">
                                Open private Kaggle kernel
                            </a>
                        ) : null}
                        {canWrite ? (
                            <DatasetActionDialog
                                title="Import result"
                                description="Register the trained ONNX model with its held-out evaluation and dataset lineage."
                            >
                                {(close) => <ExternalTrainingImportForm job={job} onSuccess={close} />}
                            </DatasetActionDialog>
                        ) : null}
                    </Inline>
                </Stack>
            </SectionCard>
        );
    if (job.status === "completed")
        return (
            <SectionCard title="Training complete">
                <p className="text-sm text-muted-foreground">
                    Review the evaluation and registered model before approving it for inspection.
                </p>
                <Link className="content-link" to="/crystal/models">
                    Open models
                </Link>
            </SectionCard>
        );
    return (
        <SectionCard title="Job progress">
            <Stack gap="md">
                <TrainingProgress job={job} />
                {job.cancel_requested ? (
                    <p className="text-sm text-muted-foreground">
                        Cancellation requested. Waiting for the worker to stop.
                    </p>
                ) : null}
                {job.error_message ? (
                    <p role="alert" className="text-sm text-destructive">
                        {job.error_message}
                    </p>
                ) : null}
            </Stack>
        </SectionCard>
    );
}

function TrainingTechnicalDetails({ job }: { job: CrystalTrainingJob }) {
    const fields = [
        ["Job ID", job.id],
        ["Dataset version ID", job.dataset_version_id],
        ["Dataset checksum", job.dataset_checksum],
        ["Base model", job.config_json.base_model],
        ["Device", job.config_json.device],
        ["Image size", job.config_json.image_size],
        ["Seed", job.seed],
        ["Model version ID", job.model_version_id],
        ["Export checksum", job.export_checksum],
        ["Created", new Date(job.created_at).toLocaleString()],
    ];
    return (
        <details className="rounded-sm border border-border p-4 text-sm">
            <summary className="cursor-pointer font-medium">Configuration and provenance</summary>
            <dl className="mt-4 grid min-w-0 gap-4 sm:grid-cols-2">
                {fields.map(([label, value]) => (
                    <div key={String(label)} className="min-w-0">
                        <dt className="text-muted-foreground">{String(label)}</dt>
                        <dd className="break-all">{value == null ? "—" : String(value)}</dd>
                    </div>
                ))}
            </dl>
        </details>
    );
}

export function TrainingJobDetails({
    job,
    canWrite,
    onBack,
}: {
    job: CrystalTrainingJob;
    canWrite: boolean;
    onBack: () => void;
}) {
    const client = useQueryClient();
    const cancel = useMutation({
        mutationFn: () => crystalApi.cancelTrainingJob(job.id),
        onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.crystal.training }),
    });
    const canCancel = canWrite && isTrainingJobActive(job);
    const error = cancel.error
        ? crystalErrorPresentation(cancel.error, "Cancel failed", "Could not cancel training job.")
        : null;
    return (
        <Stack gap="lg">
            <nav aria-label="Breadcrumb">
                <Inline>
                    <Button variant="link" onClick={onBack}>
                        Training
                    </Button>
                    <span aria-hidden="true">/</span>
                    <span className="break-words text-sm" aria-current="page">
                        {job.name}
                    </span>
                </Inline>
            </nav>
            <PageHeader
                title={job.name}
                description={`${trainingTaskLabel(job.dataset_snapshot_json?.task_type)} · ${trainingProviderLabel(job.provider)}`}
                status={<TrainingStatus status={job.status} />}
                secondaryActions={
                    canCancel ? (
                        <Button
                            variant="outline"
                            disabled={cancel.isPending || job.cancel_requested}
                            onClick={() => cancel.mutate()}
                        >
                            {job.cancel_requested ? "Cancellation requested" : "Cancel job"}
                        </Button>
                    ) : undefined
                }
            />
            {error ? (
                <p role="alert" className="text-sm text-destructive">
                    {error.description}
                </p>
            ) : null}
            <TrainingNextStep job={job} canWrite={canWrite} />
            <TrainingJobMetrics job={job} />
            <details className="rounded-sm border border-border p-4 text-sm">
                <summary className="cursor-pointer font-medium">Training logs</summary>
                <pre className="mt-4 max-h-64 overflow-auto whitespace-pre-wrap break-words">
                    {job.logs_json.length ? job.logs_json.join("\n") : "No training logs recorded yet."}
                </pre>
            </details>
            <TrainingTechnicalDetails job={job} />
        </Stack>
    );
}
