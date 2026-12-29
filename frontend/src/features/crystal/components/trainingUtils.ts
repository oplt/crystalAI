import type { CrystalDatasetVersion, CrystalModule, CrystalTrainingJob } from "@/api/crystal";

const terminal = new Set(["completed", "failed", "cancelled"]);
export function isTrainingJobActive(job: CrystalTrainingJob) {
    return !terminal.has(job.status);
}
export function shouldPollTrainingJob(job: CrystalTrainingJob) {
    return isTrainingJobActive(job) && job.status !== "waiting_import";
}
export function trainingStatusLabel(status: string) {
    const labels: Record<string, string> = {
        waiting_import: "Awaiting import",
        queued: "Queued",
        running: "Running",
        completed: "Completed",
        failed: "Failed",
        cancelled: "Cancelled",
    };
    return labels[status] ?? status.replaceAll("_", " ");
}
export function trainingProviderLabel(provider: string) {
    return provider === "local" ? "Local training" : "External training";
}
export function trainingTaskLabel(task: unknown) {
    if (task === "anomaly") return "Anomaly detection";
    return task === "detection" || task === undefined ? "Object detection" : String(task).replaceAll("_", " ");
}
export function versionTask(version: CrystalDatasetVersion | undefined) {
    return version?.manifest_json.task_type ?? "detection";
}
export function supportedTrainingVersions(versions: readonly CrystalDatasetVersion[]) {
    return versions
        .filter(
            (version) =>
                version.status === "published" && ["detection", "anomaly"].includes(String(versionTask(version))),
        )
        .sort((a, b) => b.created_at.localeCompare(a.created_at));
}
export function readyTrainingProviders(module: CrystalModule | undefined) {
    return ["external", "local"]
        .filter((name) => {
            const provider = module?.providers?.[name];
            return provider?.enabled && provider.ready;
        })
        .map((name) => ({ id: name, name: trainingProviderLabel(name) }));
}
export function trainingChoices(
    module: CrystalModule | undefined,
    provider: string,
    version: CrystalDatasetVersion | undefined,
    selectedBase: string,
) {
    const capability = module?.providers?.[provider];
    const anomaly = versionTask(version) === "anomaly";
    const bases = (capability?.base_models ?? []).filter((name) =>
        anomaly ? ["crystal_conv_autoencoder", "efficientad", "patchcore"].includes(name) : name.startsWith("yolo") && name.endsWith(".pt"),
    );
    const base = bases.includes(selectedBase) ? selectedBase : (bases[0] ?? "");
    const devices = (capability?.devices ?? []).filter((device) => !anomaly || device === "cpu");
    const ready = providerSupportsTask(capability, anomaly);
    return { anomaly, bases, base, devices, ready };
}

function providerSupportsTask(
    capability: NonNullable<CrystalModule["providers"]>[string] | undefined,
    anomaly: boolean,
) {
    return Boolean(
        capability?.enabled &&
        capability.ready &&
        capability.supported_tasks.includes(anomaly ? "anomaly" : "object_detection"),
    );
}
