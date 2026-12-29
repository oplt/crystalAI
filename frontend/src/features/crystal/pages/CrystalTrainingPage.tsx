import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { TrainingPackageDownload } from "../components/TrainingPackageDownload";
import { GraduationCap } from "lucide-react";
import { z } from "zod";
import {
    crystalApi,
    type CrystalModule,
    type CrystalTrainingJob,
    type CrystalTrainingJobExport,
    type CrystalTrainingJobImportInput,
} from "@/api/crystal";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { FormGrid } from "@/components/ui/FormGrid";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, TextField } from "../configuration/OperationForm";
import { ResourceBoundary, ResourceList, ResourcePage, UnavailableOperation } from "../configuration/ResourceView";
import { crystalErrorPresentation } from "../utils";

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);
const ACTIVE_POLL_MS = 3_000;

const createJobSchema = z.object({
    name: z.string().trim().min(1, "Job name is required.").max(128),
    dataset_version_id: z.string().trim().min(1, "Dataset version ID is required.").max(36),
    provider: z.enum(["external", "local"]),
    epochs: z.coerce.number().int().min(1).max(1000).default(10),
    batch_size: z.coerce.number().int().min(1).max(1024).default(16),
    image_size: z.coerce.number().int().min(32).max(4096).default(640),
    learning_rate: z.coerce.number().gt(0).max(1).default(0.001),
    seed: z.coerce.number().int().min(0).default(42),
    base_model: z.enum(["yolo11n.pt", "yolo11s.pt", "yolo11m.pt", "yolo11l.pt", "yolo11x.pt"]).default("yolo11n.pt"),
    device: z.enum(["cpu", "cuda:0", "cuda:1", "cuda:2", "cuda:3"]).default("cpu"),
    idempotency_key: z.string().trim().min(1, "Idempotency key is required.").max(128),
});

const importSchema = z
    .object({
        file: z.instanceof(File).refine((file) => file.size > 0, "Choose a model artifact."),
        datasetChecksum: z.string().regex(/^[0-9a-f]{64}$/, "Use the published dataset checksum."),
        map50: z.coerce.number().min(0).max(1),
        map50_95: z.coerce.number().min(0).max(1),
        precision: z.coerce.number().min(0).max(1),
        recall: z.coerce.number().min(0).max(1),
        modelName: z.string().trim().max(128).optional(),
        version: z.string().trim().max(64).optional(),
    })
    .transform(({ map50, map50_95, precision, recall, ...rest }) => ({
        ...rest,
        evaluation: { map50, map50_95, precision, recall },
    }));

function ExternalImportForm({ job }: { job: CrystalTrainingJob }) {
    return (
        <OperationForm
            schema={importSchema}
            mutationFn={(input: Omit<CrystalTrainingJobImportInput, "jobId">) =>
                crystalApi.importTrainingJob({ ...input, jobId: job.id })
            }
            invalidate={[queryKeys.crystal.training]}
            label={`Import model for ${job.name}`}
        >
            <TextField name="file" label="ONNX model artifact" type="file" required accept=".onnx" />
            <TextField
                name="datasetChecksum"
                label="Dataset checksum"
                required
                defaultValue={job.dataset_checksum ?? ""}
            />
            <p className="text-xs text-muted-foreground">Held-out evaluation metrics, each from 0 to 1.</p>
            <TextField name="map50" label="mAP50" type="number" step="any" min={0} max={1} required />
            <TextField name="map50_95" label="mAP50–95" type="number" step="any" min={0} max={1} required />
            <TextField name="precision" label="Precision" type="number" step="any" min={0} max={1} required />
            <TextField name="recall" label="Recall" type="number" step="any" min={0} max={1} required />
            <TextField name="modelName" label="Model name" maxLength={128} />
            <TextField name="version" label="Model version" maxLength={64} />
        </OperationForm>
    );
}

function isJobActive(job: CrystalTrainingJob): boolean {
    return !TERMINAL_STATUSES.has(job.status.toLowerCase());
}

function shouldPollJob(job: CrystalTrainingJob): boolean {
    return isJobActive(job) && job.status.toLowerCase() !== "waiting_import";
}

function statusVariant(status: string): "success" | "warning" | "destructive" | "outline" {
    const normalized = status.toLowerCase();
    if (normalized === "completed") return "success";
    if (normalized === "failed") return "destructive";
    if (normalized === "waiting_import" || normalized === "running" || normalized === "queued") return "warning";
    return "outline";
}

function ExternalImportSection({ job, canWrite }: { job: CrystalTrainingJob; canWrite: boolean }) {
    if (job.provider !== "external" || job.status !== "waiting_import" || !canWrite) return null;
    return <ExternalImportForm job={job} />;
}

function TrainingJobRow({
    job,
    onCancel,
    cancelling,
    onExport,
    exportInfo,
    canWrite,
}: {
    job: CrystalTrainingJob;
    onCancel: (jobId: string) => void;
    cancelling: boolean;
    onExport: (jobId: string) => void;
    exportInfo: CrystalTrainingJobExport | undefined;
    canWrite: boolean;
}) {
    const active = isJobActive(job);
    return (
        <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{job.name}</span>
                    <Badge variant={statusVariant(job.status)}>{job.status}</Badge>
                    <Badge variant="outline">{job.provider}</Badge>
                </div>
                <div className="flex items-center gap-2">
                    <Button type="button" variant="outline" size="sm" onClick={() => onExport(job.id)}>
                        Export details
                    </Button>
                    {active && canWrite ? (
                        <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={cancelling}
                            onClick={() => onCancel(job.id)}
                        >
                            Cancel job
                        </Button>
                    ) : null}
                </div>
            </div>
            <p className="text-xs text-muted-foreground">
                Dataset version: {job.dataset_version_id} · Epoch {job.current_epoch}/{job.total_epochs} · Seed{" "}
                {job.seed}
            </p>
            <p className="text-xs text-muted-foreground">
                Dataset checksum: {job.dataset_checksum ?? "pending"} · Model version:{" "}
                {job.model_version_id ?? "pending"}
            </p>
            {job.error_message ? (
                <p role="alert" className="text-xs text-destructive">
                    {job.error_message}
                </p>
            ) : null}
            {exportInfo ? (
                <div className="rounded-sm border border-border bg-muted p-2 text-xs">
                    <p>Checksum: {exportInfo.export_checksum ?? "pending"}</p>
                    {exportInfo.download_url ? <TrainingPackageDownload jobId={job.id} /> : null}
                </div>
            ) : null}
            <ExternalImportSection job={job} canWrite={canWrite} />
        </div>
    );
}

function CreateTrainingJobSection({ localEnabled }: { localEnabled: boolean }) {
    const providerOptions = localEnabled
        ? [
              { id: "external", name: "External package export/import" },
              { id: "local", name: "Local isolated trainer" },
          ]
        : [{ id: "external", name: "External package export/import" }];
    return (
        <SectionCard
            descriptionAsTooltip
            title="Create training job"
            description="Submit an immutable published dataset version for external export/import or isolated local training."
        >
            <OperationForm
                schema={createJobSchema}
                mutationFn={(payload) => crystalApi.createTrainingJob(payload)}
                invalidate={[queryKeys.crystal.training]}
                label="Start training"
            >
                <FormGrid columns="3" className="[&>*]:min-w-0">
                    <TextField name="name" label="Job name" required maxLength={128} />
                    <TextField name="dataset_version_id" label="Published dataset version ID" required maxLength={36} />
                    <RecordSelect name="provider" label="Provider" options={providerOptions} defaultValue="external" />
                </FormGrid>
                <div className="grid w-full min-w-0 grid-cols-1 items-start gap-[var(--layout-gap,0.75rem)] @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-5 [&>*]:min-w-0">
                    <TextField name="epochs" label="Epochs" type="number" defaultValue="10" min={1} max={1000} />
                    <TextField
                        name="batch_size"
                        label="Batch size"
                        type="number"
                        defaultValue="16"
                        min={1}
                        max={1024}
                    />
                    <TextField
                        name="image_size"
                        label="Image size"
                        type="number"
                        defaultValue="640"
                        min={10}
                        max={4096}
                    />
                    <TextField
                        name="learning_rate"
                        label="Learning rate"
                        type="number"
                        step="0.0001"
                        defaultValue="0.001"
                    />
                    <TextField name="seed" label="Seed" type="number" defaultValue="42" min={0} />
                </div>
                <FormGrid columns="3" className="[&>*]:min-w-0">
                    <RecordSelect
                        name="base_model"
                        label="Base model"
                        options={[
                            { id: "yolo11n.pt", name: "yolo11n.pt" },
                            { id: "yolo11s.pt", name: "yolo11s.pt" },
                            { id: "yolo11m.pt", name: "yolo11m.pt" },
                        ]}
                        defaultValue="yolo11n.pt"
                    />
                    <RecordSelect
                        name="device"
                        label="Device"
                        options={[
                            { id: "cpu", name: "CPU" },
                            { id: "cuda:0", name: "CUDA 0" },
                        ]}
                        defaultValue="cpu"
                    />
                    <TextField
                        name="idempotency_key"
                        label="Idempotency key"
                        required
                        maxLength={128}
                        defaultValue="train-job-1"
                    />
                </FormGrid>
            </OperationForm>
        </SectionCard>
    );
}

function TrainingJobsListSection({ canWrite }: { canWrite: boolean }) {
    const queryClient = useQueryClient();
    const [exportsByJob, setExportsByJob] = useState<Record<string, CrystalTrainingJobExport>>({});
    const [exportError, setExportError] = useState<string | null>(null);
    const jobsQuery = useQuery({
        queryKey: queryKeys.crystal.training,
        queryFn: ({ signal }) => crystalApi.listTrainingJobs(signal),
        refetchInterval: (query) => {
            if (query.state.status === "error") return false;
            const jobs = query.state.data ?? [];
            return jobs.some(shouldPollJob) ? ACTIVE_POLL_MS : false;
        },
        refetchIntervalInBackground: false,
    });
    const cancelMutation = useMutation({
        mutationFn: (jobId: string) => crystalApi.cancelTrainingJob(jobId),
        onSuccess: async () => {
            await queryClient.invalidateQueries({ queryKey: queryKeys.crystal.training });
        },
    });
    const handleExport = async (jobId: string) => {
        setExportError(null);
        try {
            const info = await crystalApi.exportTrainingJob(jobId);
            setExportsByJob((prev) => ({ ...prev, [jobId]: info }));
        } catch (error) {
            setExportError(
                crystalErrorPresentation(error, "Export failed", "Could not export training job.").description,
            );
        }
    };
    const cancelError = cancelMutation.error
        ? crystalErrorPresentation(cancelMutation.error, "Cancel failed", "Could not cancel training job.")
        : null;

    return (
        <ResourceBoundary query={jobsQuery}>
            <SectionCard
                descriptionAsTooltip
                title="Training jobs"
                description="Active jobs poll until they reach a terminal state."
            >
                {cancelError ? (
                    <p role="alert" className="mb-3 text-sm text-destructive">
                        {cancelError.description}
                    </p>
                ) : null}
                {exportError ? (
                    <p role="alert" className="mb-3 text-sm text-destructive">
                        {exportError}
                    </p>
                ) : null}
                <ResourceList
                    items={jobsQuery.data ?? []}
                    empty="No training jobs submitted yet."
                    render={(job) => (
                        <TrainingJobRow
                            job={job}
                            onCancel={(id) => cancelMutation.mutate(id)}
                            cancelling={cancelMutation.isPending}
                            onExport={(id) => void handleExport(id)}
                            exportInfo={exportsByJob[job.id]}
                            canWrite={canWrite}
                        />
                    )}
                />
            </SectionCard>
        </ResourceBoundary>
    );
}

function findTrainingModule(modules: readonly CrystalModule[] | undefined): CrystalModule | undefined {
    return modules?.find((module) => module.key === "training");
}

function isLocalProviderReady(module: CrystalModule | undefined): boolean {
    const local = module?.providers?.local;
    return Boolean(local?.enabled && local.ready);
}

function TrainingCapabilityCard({
    trainingModule,
    localEnabled,
}: {
    trainingModule: CrystalModule;
    localEnabled: boolean;
}) {
    if (!trainingModule.reason) return null;
    return (
        <SectionCard title="Training capability status">
            <div className="flex flex-wrap items-center gap-2">
                <Badge variant={localEnabled ? "success" : "warning"}>{trainingModule.state ?? "degraded"}</Badge>
                <Badge variant="outline">
                    {trainingModule.eligible_for_production ? "Production eligible" : "Not production eligible"}
                </Badge>
            </div>
            <p className="mt-2 text-sm text-muted-foreground">{trainingModule.reason}</p>
            {Object.entries(trainingModule.providers ?? {}).map(([name, capability]) => (
                <p key={name} className="mt-2 text-sm text-muted-foreground">
                    {name}: {capability.enabled && capability.ready ? "Ready" : "Unavailable"}. {capability.reason}
                    {" Supported tasks: "}
                    {capability.supported_tasks.join(", ")}
                </p>
            ))}
        </SectionCard>
    );
}

function TrainingPageBody({
    trainingModule,
    enabled,
    localEnabled,
    canWrite,
}: {
    trainingModule: CrystalModule | undefined;
    enabled: boolean;
    localEnabled: boolean;
    canWrite: boolean;
}) {
    if (!enabled)
        return (
            <UnavailableOperation
                title="Training disabled"
                label="Start training"
                explanation={trainingModule?.reason ?? "Training is disabled in this installation."}
            />
        );
    return (
        <>
            {trainingModule ? (
                <TrainingCapabilityCard trainingModule={trainingModule} localEnabled={localEnabled} />
            ) : null}
            <ResponsiveCardGrid columns={2}>
                {canWrite ? <CreateTrainingJobSection localEnabled={localEnabled} /> : null}
                <TrainingJobsListSection canWrite={canWrite} />
            </ResponsiveCardGrid>
        </>
    );
}

export default function CrystalTrainingPage() {
    const overviewQuery = useQuery({
        queryKey: queryKeys.crystal.overview(),
        queryFn: ({ signal }) => crystalApi.overview(signal),
    });
    const trainingModule = findTrainingModule(overviewQuery.data?.modules);
    const enabled = Boolean(trainingModule && trainingModule.available && trainingModule.state !== "disabled");
    const localEnabled = enabled && isLocalProviderReady(trainingModule);
    const canWrite = overviewQuery.data?.role === "owner" || overviewQuery.data?.role === "editor";

    return (
        <ResourcePage
            title="Model training"
            description="Manage dataset training jobs, external package export/import, and cancellation."
            icon={GraduationCap}
        >
            <ResourceBoundary query={overviewQuery}>
                <TrainingPageBody
                    trainingModule={trainingModule}
                    enabled={enabled}
                    localEnabled={localEnabled}
                    canWrite={canWrite}
                />
            </ResourceBoundary>
        </ResourcePage>
    );
}
