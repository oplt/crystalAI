import { useState } from "react";
import { Trash2 } from "lucide-react";
import type { CrystalTrainingJob } from "@/api/crystal";
import { PageToolbar } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { DatasetRecords } from "../configuration/DatasetPresentation";
import { RecordSelect } from "../configuration/OperationForm";
import { trainingProviderLabel, trainingStatusLabel, trainingTaskLabel } from "./trainingUtils";

export function TrainingStatus({ status }: { status: string }) {
    const variant = status === "completed" ? "success" : status === "failed" ? "destructive" : "outline";
    return <Badge variant={variant}>{trainingStatusLabel(status)}</Badge>;
}

export function TrainingProgress({ job }: { job: CrystalTrainingJob }) {
    if (job.status === "waiting_import")
        return <span className="text-sm text-muted-foreground">Train externally, then import</span>;
    if (job.status !== "running")
        return <span className="text-sm text-muted-foreground">{trainingStatusLabel(job.status)}</span>;
    const value = Number.isFinite(job.progress) ? Math.max(0, Math.min(1, job.progress)) * 100 : null;
    return (
        <div className="min-w-32 space-y-2">
            <p className="text-sm">
                {job.dataset_snapshot_json?.task_type === "anomaly" ? "Step" : "Epoch"} {job.current_epoch} of{" "}
                {job.total_epochs}
            </p>
            <Progress value={value} aria-label={`Training progress for ${job.name}`} />
        </div>
    );
}

export function TrainingJobList({
    jobs,
    onOpen,
    onDelete,
}: {
    jobs: readonly CrystalTrainingJob[];
    onOpen: (id: string) => void;
    onDelete?: (id: string) => void;
}) {
    const [search, setSearch] = useState("");
    const [status, setStatus] = useState("all");
    const filtered = jobs.filter(
        (job) =>
            job.name.toLowerCase().includes(search.trim().toLowerCase()) && (status === "all" || job.status === status),
    );
    return (
        <SectionCard
            title="Training jobs"
            description="Open a job to follow progress, download its package or import trained results."
        >
            <div className="space-y-4">
                {jobs.length > 0 ? (
                    <PageToolbar className="items-end justify-start">
                        <div className="min-w-0 flex-1">
                            <Input
                                aria-label="Search training jobs"
                                type="search"
                                placeholder="Search training jobs"
                                value={search}
                                onChange={(event) => setSearch(event.target.value)}
                            />
                        </div>
                        <div className="w-full sm:w-48">
                            <RecordSelect
                                name="job_status"
                                label="Job status"
                                value={status}
                                onChange={(event) => setStatus(event.target.value)}
                                options={[
                                    { id: "all", name: "All statuses" },
                                    ...Array.from(new Set(jobs.map((job) => job.status))).map((value) => ({
                                        id: value,
                                        name: trainingStatusLabel(value),
                                    })),
                                ]}
                            />
                        </div>
                    </PageToolbar>
                ) : null}
                {!jobs.length ? (
                    <p className="text-sm text-muted-foreground">
                        No training jobs submitted yet. Create a job from a published dataset version to get started.
                    </p>
                ) : !filtered.length ? (
                    <p className="text-sm text-muted-foreground">No jobs match these filters.</p>
                ) : (
                    <DatasetRecords key={`${search}-${status}`} items={filtered}>
                        {(visible) => (
                            <div className="overflow-x-auto">
                                <Table aria-label="Training jobs">
                                    <TableHeader>
                                        <TableRow>
                                            {["Job", "Task", "Provider", "Status", "Progress", "Created", "Action"].map(
                                                (label) => (
                                                    <TableHead key={label} scope="col">
                                                        {label}
                                                    </TableHead>
                                                ),
                                            )}
                                        </TableRow>
                                    </TableHeader>
                                    <TableBody>
                                        {visible.map((job) => (
                                            <TableRow key={job.id}>
                                                <TableCell className="font-medium">{job.name}</TableCell>
                                                <TableCell>
                                                    {trainingTaskLabel(job.dataset_snapshot_json?.task_type)}
                                                </TableCell>
                                                <TableCell>{trainingProviderLabel(job.provider)}</TableCell>
                                                <TableCell>
                                                    <TrainingStatus status={job.status} />
                                                </TableCell>
                                                <TableCell>
                                                    <TrainingProgress job={job} />
                                                </TableCell>
                                                <TableCell>{new Date(job.created_at).toLocaleDateString()}</TableCell>
                                                <TableCell>
                                                    <div className="flex gap-2">
                                                        <Button
                                                            variant="outline"
                                                            size="sm"
                                                            aria-label={`View ${job.name}`}
                                                            onClick={() => onOpen(job.id)}
                                                        >
                                                            View job
                                                        </Button>
                                                        {onDelete ? (
                                                            <Button
                                                                variant="outline"
                                                                size="sm"
                                                                aria-label={`Delete ${job.name}`}
                                                                onClick={() => onDelete(job.id)}
                                                            >
                                                                <Trash2 aria-hidden="true" className="size-4" />
                                                            </Button>
                                                        ) : null}
                                                    </div>
                                                </TableCell>
                                            </TableRow>
                                        ))}
                                    </TableBody>
                                </Table>
                            </div>
                        )}
                    </DatasetRecords>
                )}
            </div>
        </SectionCard>
    );
}
