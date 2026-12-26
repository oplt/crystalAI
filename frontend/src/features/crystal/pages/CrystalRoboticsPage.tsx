import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Play, XCircle } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { crystalApi, type CrystalRoboticsJob } from "@/api/crystal";
import { LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

const TERMINAL_STATUSES = new Set(["cancelled", "failed", "succeeded", "completed"]);
const TARGET_LABEL = "crystal_asymmetric_pyramid_v1";
const SCENE_ID = "panda_table_pick_v1";

function isActive(job: CrystalRoboticsJob): boolean {
    return !TERMINAL_STATUSES.has(job.status);
}

function formatStatus(status: string): string {
    return status.replaceAll("_", " ");
}

function RoboticsJobCard({
    job,
    onCancel,
    cancelling,
}: {
    job: CrystalRoboticsJob;
    onCancel: (jobId: string) => void;
    cancelling: boolean;
}) {
    const evidence = job.evidence ?? [];
    return (
        <article className="rounded-lg border border-border/70 p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                    <h3 className="font-semibold">{formatStatus(job.status)}</h3>
                    <p className="break-all text-xs text-muted-foreground">Job {job.id}</p>
                </div>
                {isActive(job) && job.status !== "cancel_requested" && (
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={cancelling}
                        onClick={() => onCancel(job.id)}
                    >
                        <XCircle aria-hidden="true" />
                        Cancel
                    </Button>
                )}
            </div>
            <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-3">
                <div>
                    <dt className="text-muted-foreground">Scene</dt>
                    <dd>{job.input.simulation_scene_id ?? SCENE_ID}</dd>
                </div>
                <div>
                    <dt className="text-muted-foreground">Seed</dt>
                    <dd>{job.input.simulation_seed}</dd>
                </div>
                <div>
                    <dt className="text-muted-foreground">Calibration config</dt>
                    <dd className="break-all">{job.configuration_id}</dd>
                </div>
            </dl>
            {evidence.length > 0 && (
                <ol aria-label={`Evidence for job ${job.id}`} className="mt-4 grid gap-2 border-l pl-4">
                    {evidence.map((item, index) => (
                        <li key={`${item.stage}-${item.occurred_at}-${index}`} className="text-sm">
                            <span className="font-medium">{formatStatus(item.stage)}</span>
                            <span className="text-muted-foreground"> — {item.summary}</span>
                            <time className="ml-2 text-xs text-muted-foreground" dateTime={item.occurred_at}>
                                {new Date(item.occurred_at).toLocaleString()}
                            </time>
                        </li>
                    ))}
                </ol>
            )}
        </article>
    );
}

export default function CrystalRoboticsPage() {
    const queryClient = useQueryClient();
    const [configurationId, setConfigurationId] = useState("");
    const [seed, setSeed] = useState("0");
    const [timeoutSeconds, setTimeoutSeconds] = useState("90");
    const configurations = useQuery({
        queryKey: ["crystal", "robotics", "configurations"],
        queryFn: ({ signal }) => crystalApi.listRoboticsConfigurations(signal),
    });
    const jobs = useQuery({
        queryKey: ["crystal", "robotics", "jobs"],
        queryFn: ({ signal }) => crystalApi.listRoboticsJobs(signal),
        refetchInterval: (query) =>
            query.state.data?.some(isActive) ? 2000 : false,
    });
    useEffect(() => {
        if (!configurationId && configurations.data?.[0]) {
            setConfigurationId(configurations.data[0].id);
        }
    }, [configurationId, configurations.data]);
    const invalidateJobs = async () =>
        queryClient.invalidateQueries({ queryKey: ["crystal", "robotics", "jobs"] });
    const createJob = useMutation({
        mutationFn: () =>
            crystalApi.createRoboticsJob({
                configuration_id: configurationId,
                task: "simulation_pick",
                simulation_frame_id: `pick-${crypto.randomUUID()}`,
                object_label: TARGET_LABEL,
                simulation_scene_id: SCENE_ID,
                simulation_seed: Number(seed),
                timeout_seconds: Number(timeoutSeconds),
            }),
        onSuccess: invalidateJobs,
    });
    const cancelJob = useMutation({
        mutationFn: (jobId: string) => crystalApi.cancelRoboticsJob(jobId),
        onSuccess: invalidateJobs,
    });

    function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        createJob.mutate();
    }

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title="Simulation robotics"
                    description="Submit, monitor and cancel isolated simulation picking jobs."
                    icon={<Bot aria-hidden="true" />}
                />
                <Alert variant="warning" role="note" className="rounded-lg p-4">
                    Simulation-only workflow. This software is not a certified safety controller and does not
                    authorize physical robot commands. A compatible Panda MoveIt/ros2_control stack, Gazebo
                    Harmonic scene, calibrated camera, and target-keypoint detector must already be running
                    under the isolated <code>/simulation/</code> namespace.
                </Alert>
                <QueryBoundary
                    isLoading={configurations.isLoading || jobs.isLoading}
                    isError={configurations.isError || jobs.isError}
                    error={configurations.error ?? jobs.error}
                    errorTitle="Simulation robotics unavailable"
                    onRetry={() => {
                        void configurations.refetch();
                        void jobs.refetch();
                    }}
                    loadingFallback={<LoadingState label="Loading robotics configuration and jobs" />}
                >
                    <SectionCard
                        title="New simulation pick"
                        description="The backend validates approved calibration lineage, workspace bounds, uncertainty and every workflow transition."
                    >
                        {configurations.data?.length ? (
                            <form className="grid gap-4 md:grid-cols-4" onSubmit={submit}>
                                <div className="grid gap-2 md:col-span-2">
                                    <Label htmlFor="robotics-configuration">Approved calibration configuration</Label>
                                    <NativeSelect
                                        id="robotics-configuration"
                                        value={configurationId}
                                        onChange={(event) => setConfigurationId(event.target.value)}
                                        required
                                    >
                                        {configurations.data.map((configuration) => (
                                            <option key={configuration.id} value={configuration.id}>
                                                {configuration.name} — {configuration.camera_id}
                                            </option>
                                        ))}
                                    </NativeSelect>
                                </div>
                                <div className="grid gap-2">
                                    <Label htmlFor="robotics-seed">Scenario seed</Label>
                                    <Input
                                        id="robotics-seed"
                                        type="number"
                                        min={0}
                                        max={4_294_967_295}
                                        value={seed}
                                        onChange={(event) => setSeed(event.target.value)}
                                        required
                                    />
                                </div>
                                <div className="grid gap-2">
                                    <Label htmlFor="robotics-timeout">Timeout (seconds)</Label>
                                    <Input
                                        id="robotics-timeout"
                                        type="number"
                                        min={1}
                                        max={120}
                                        value={timeoutSeconds}
                                        onChange={(event) => setTimeoutSeconds(event.target.value)}
                                        required
                                    />
                                </div>
                                <div className="md:col-span-4">
                                    <Button
                                        type="submit"
                                        disabled={
                                            createJob.isPending ||
                                            !configurationId ||
                                            !Number.isInteger(Number(seed)) ||
                                            Number(seed) < 0 ||
                                            Number(seed) > 4_294_967_295 ||
                                            !Number.isFinite(Number(timeoutSeconds)) ||
                                            Number(timeoutSeconds) <= 0 ||
                                            Number(timeoutSeconds) > 120
                                        }
                                    >
                                        <Play aria-hidden="true" />
                                        Queue simulation pick
                                    </Button>
                                </div>
                            </form>
                        ) : (
                            <p className="text-sm text-muted-foreground">
                                No approved robotics calibration configuration is available. Create one from an
                                approved camera calibration before submitting simulation jobs.
                            </p>
                        )}
                        {createJob.isError && (
                            <p role="alert" className="mt-3 text-sm text-destructive">
                                {createJob.error instanceof Error
                                    ? createJob.error.message
                                    : "The simulation job could not be queued."}
                            </p>
                        )}
                        {cancelJob.isError && (
                            <p role="alert" className="mt-3 text-sm text-destructive">
                                {cancelJob.error instanceof Error
                                    ? cancelJob.error.message
                                    : "The simulation job could not be cancelled."}
                            </p>
                        )}
                    </SectionCard>
                    <SectionCard
                        title="Jobs and evidence"
                        description="Active jobs refresh every two seconds. Terminal results and ordered stage evidence remain visible."
                    >
                        {jobs.data?.length ? (
                            <div className="grid gap-3">
                                {jobs.data.map((job) => (
                                    <RoboticsJobCard
                                        key={job.id}
                                        job={job}
                                        onCancel={(jobId) => cancelJob.mutate(jobId)}
                                        cancelling={cancelJob.isPending}
                                    />
                                ))}
                            </div>
                        ) : (
                            <p className="text-sm text-muted-foreground">
                                No simulation picking jobs have been submitted.
                            </p>
                        )}
                    </SectionCard>
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
