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
    const labels: Record<string, string> = {
        local: "Local training",
        external: "External training",
        kaggle: "Kaggle (remote CPU)",
        colab: "Google Colab (remote CPU)",
    };
    return labels[provider] ?? provider;
}
export function trainingTaskLabel(task: unknown) {
    if (task === "anomaly") return "Anomaly detection";
    return task === "detection" || task === undefined ? "Object detection" : String(task).replaceAll("_", " ");
}
export function versionTask(version: CrystalDatasetVersion | undefined) {
    const task = version?.manifest_json.task_type;
    return typeof task === "string" ? task : "detection";
}
export function supportedTrainingVersions(versions: readonly CrystalDatasetVersion[]) {
    return versions
        .filter(
            (version) =>
                version.status === "published" &&
                ["detection", "anomaly", "classification", "semantic_segmentation"].includes(
                    String(versionTask(version)),
                ),
        )
        .sort((a, b) => b.created_at.localeCompare(a.created_at));
}
export function readyTrainingProviders(module: CrystalModule | undefined) {
    return ["external", "local", "kaggle", "colab"]
        .filter((name) => {
            const provider = module?.providers?.[name];
            return provider?.enabled && provider.ready;
        })
        .map((name) => ({ id: name, name: trainingProviderLabel(name) }));
}

export const ALL_TRAINING_PROVIDERS = ["local", "external", "kaggle", "colab"] as const;

export function allTrainingProviders() {
    return ALL_TRAINING_PROVIDERS.map((name) => ({ id: name, name: trainingProviderLabel(name) }));
}

const FALLBACK_DETECTION_BASES = [
    "yolo11n.pt",
    "yolo11s.pt",
    "yolo11m.pt",
    "yolo11l.pt",
    "yolo11x.pt",
    "yolo26n.pt",
    "yolo26s.pt",
    "yolo26m.pt",
    "yolo26l.pt",
    "yolo26x.pt",
];
const FALLBACK_ANOMALY_BASES = ["crystal_conv_autoencoder", "efficientad", "patchcore"];
const FALLBACK_CLASSIFICATION_BASES = ["crystal_classifier"];
const FALLBACK_SEGMENTATION_BASES = ["crystal_binary_segmenter"];
const FALLBACK_DEVICES = ["cpu", "cuda:0", "cuda:1", "cuda:2", "cuda:3"];

export function trainingChoices(
    module: CrystalModule | undefined,
    provider: string,
    version: CrystalDatasetVersion | undefined,
    selectedBase: string,
) {
    const capability = module?.providers?.[provider];
    const task = versionTask(version);
    // Local worker readiness is resolved on demand at job creation; fall back to
    // the approved catalog when no worker has published readiness yet.
    const useFallback = provider === "local" && !(capability?.base_models?.length);
    return {
        anomaly: task === "anomaly",
        supervised: isSupervisedTask(task),
        task,
        ...baseChoices(capability, task, useFallback, selectedBase),
        devices: deviceChoices(capability, task, useFallback),
        ready: providerReady(capability, task, useFallback),
    };
}

function isSupervisedTask(task: string) {
    return task === "classification" || task === "semantic_segmentation";
}

function baseChoices(
    capability: NonNullable<CrystalModule["providers"]>[string] | undefined,
    task: string,
    useFallback: boolean,
    selectedBase: string,
) {
    const catalog = useFallback ? fallbackBases(task) : (capability?.base_models ?? []);
    const bases = catalog.filter((name) => baseMatchesTask(name, task));
    return { bases, base: bases.includes(selectedBase) ? selectedBase : (bases[0] ?? "") };
}

function deviceChoices(
    capability: NonNullable<CrystalModule["providers"]>[string] | undefined,
    task: string,
    useFallback: boolean,
) {
    const devices = useFallback ? FALLBACK_DEVICES : (capability?.devices ?? []);
    return devices.filter((device) => supportsDevice(task, device));
}

function fallbackBases(task: string) {
    if (task === "anomaly") return FALLBACK_ANOMALY_BASES;
    if (task === "classification") return FALLBACK_CLASSIFICATION_BASES;
    if (task === "semantic_segmentation") return FALLBACK_SEGMENTATION_BASES;
    return FALLBACK_DETECTION_BASES;
}

function baseMatchesTask(name: string, task: string) {
    if (task === "anomaly") return FALLBACK_ANOMALY_BASES.includes(name);
    if (task === "classification") return FALLBACK_CLASSIFICATION_BASES.includes(name);
    if (task === "semantic_segmentation") return FALLBACK_SEGMENTATION_BASES.includes(name);
    return name.startsWith("yolo") && name.endsWith(".pt");
}

function supportsDevice(task: string, device: string) {
    return !["anomaly", "classification", "semantic_segmentation"].includes(task) || device === "cpu";
}

function providerReady(
    capability: NonNullable<CrystalModule["providers"]>[string] | undefined,
    task: string,
    useFallback: boolean,
) {
    return useFallback ? Boolean(capability?.enabled) : providerSupportsTask(capability, task);
}

function providerSupportsTask(
    capability: NonNullable<CrystalModule["providers"]>[string] | undefined,
    task: string,
) {
    type ProviderTask = NonNullable<NonNullable<CrystalModule["providers"]>[string]>["supported_tasks"][number];
    const providerTask: ProviderTask | undefined =
        task === "detection"
            ? "object_detection"
            : task === "anomaly" || task === "classification" || task === "semantic_segmentation"
              ? task
              : undefined;
    return Boolean(
        capability?.enabled &&
        capability.ready &&
        providerTask && capability.supported_tasks.includes(providerTask),
    );
}
