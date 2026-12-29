import type { ReactNode } from "react";
import type { CrystalCamera, CrystalCameraHealth } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";

function numberMetric(metrics: Record<string, unknown>, key: string): number | undefined {
    const value = metrics[key];
    return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function stringMetric(metrics: Record<string, unknown>, key: string): string | null {
    const value = metrics[key];
    return typeof value === "string" ? value : null;
}

function formatDate(value: string | null | undefined): string {
    if (!value || !Number.isFinite(Date.parse(value))) return "Never";
    return new Date(value).toLocaleString();
}

function formatFps(value: number | undefined): string {
    return value === undefined ? "—" : `${value} fps`;
}

function displayMetric(value: number | undefined): ReactNode {
    return value === undefined ? "—" : value;
}

function statusVariant(status: string, stale: boolean): "success" | "destructive" | "warning" | "outline" {
    if (stale || status === "offline") return "warning";
    if (status === "error") return "destructive";
    if (status === "active") return "success";
    return "outline";
}

function statusLabel(status: string, stale: boolean): string {
    return stale ? `${status} (stale)` : status;
}

function HealthMetric({ label, value }: { label: string; value: ReactNode }) {
    return (
        <div>
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="mt-1 font-medium">{value}</dd>
        </div>
    );
}

function HealthError({ message }: { message: string | null }) {
    if (!message) return null;
    return (
        <p role="alert" className="mt-2 text-sm text-destructive-deep">
            {message}
        </p>
    );
}

type CameraHealthPanelProps = {
    camera: CrystalCamera;
    health?: CrystalCameraHealth;
};

export function CameraHealthPanel({ camera, health }: CameraHealthPanelProps) {
    const metrics = health?.metrics ?? {};
    const status = health?.status ?? camera.status;
    const stale = health?.stale ?? false;
    const fps = numberMetric(metrics, "fps");
    const acquired = numberMetric(metrics, "frames_acquired");
    const inferred = numberMetric(metrics, "frames_inferred");
    const dropped = numberMetric(metrics, "frames_dropped");
    const missed = numberMetric(metrics, "missed_triggers");
    const timeouts = numberMetric(metrics, "trigger_timeouts");
    const lastError = stringMetric(metrics, "last_error");
    const heartbeat = health?.last_heartbeat_at ?? camera.last_heartbeat_at;

    return (
        <SectionCard
            descriptionAsTooltip
            title="Camera health"
            description="Runtime heartbeat and acquisition metrics."
            action={<Badge variant={statusVariant(status, stale)}>{statusLabel(status, stale)}</Badge>}
        >
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                <HealthMetric label="Frame rate" value={formatFps(fps)} />
                <HealthMetric label="Frames acquired" value={displayMetric(acquired)} />
                <HealthMetric label="Frames inferred" value={displayMetric(inferred)} />
                <HealthMetric label="Dropped" value={displayMetric(dropped)} />
                <HealthMetric label="Missed triggers" value={displayMetric(missed)} />
                <HealthMetric label="Trigger timeouts" value={displayMetric(timeouts)} />
            </dl>
            <p className="mt-4 text-sm text-muted-foreground">Last heartbeat: {formatDate(heartbeat)}</p>
            <HealthError message={lastError} />
        </SectionCard>
    );
}
