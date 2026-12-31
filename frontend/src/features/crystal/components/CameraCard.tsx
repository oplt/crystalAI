import { Fragment } from "react";
import { Camera, Pencil, ScanEye, Trash2 } from "lucide-react";
import type { CrystalCamera } from "@/api/crystal";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useCrystalCameraHealth } from "../hooks/useCrystalCameras";
import { CameraLiveWorkspace } from "./CameraLiveWorkspace";

function rtspLocation(value: string): string {
    try {
        const parsed = new URL(value);
        return `RTSP ${parsed.host}${parsed.pathname}`;
    } catch {
        return "RTSP source";
    }
}

function sourceLocation(camera: CrystalCamera): string {
    const config = camera.source_config_json;
    if (camera.source_type === "mp4") return typeof config.path === "string" ? config.path : "MP4 source";
    if (camera.source_type === "usb") {
        return typeof config.device === "string" || typeof config.device === "number"
            ? `Device ${config.device}`
            : "USB source";
    }
    return typeof config.url === "string" ? rtspLocation(config.url) : "RTSP source";
}

function statusVariant(status: string): "success" | "destructive" | "warning" | "outline" {
    if (status === "active") return "success";
    if (status === "error") return "destructive";
    if (status === "offline") return "warning";
    return "outline";
}

function CameraLiveExpansion({ camera }: { camera: CrystalCamera }) {
    const health = useCrystalCameraHealth(camera.id, true, camera.status);
    return (
        <CameraLiveWorkspace
            camera={camera}
            health={health.data}
            healthLoading={health.isLoading}
            healthError={health.error}
            onRetryHealth={() => void health.refetch()}
        />
    );
}

type CameraCardProps = {
    camera: CrystalCamera;
    stationName?: string;
    expanded: boolean;
    onToggleLive: (camera: CrystalCamera) => void;
    onEdit: (camera: CrystalCamera) => void;
    onDelete: (camera: CrystalCamera) => void;
};

export function CameraCard({ camera, stationName, expanded, onToggleLive, onEdit, onDelete }: CameraCardProps) {
    const expansionId = `camera-live-${camera.id}`;
    return (
        <Fragment>
            <tr className="border-b border-border last:border-b-0">
                <td className="max-w-0 truncate py-2.5 pr-3 font-medium">
                    <span className="flex min-w-0 items-center gap-1.5">
                        <Camera className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                        <span className="truncate">{camera.name}</span>
                    </span>
                </td>
                <td className="max-w-0 truncate py-2.5 pr-3 text-muted-foreground">
                    {stationName ?? `Station ${camera.station_id}`}
                </td>
                <td className="py-2.5 pr-3">
                    <Badge variant="outline">{camera.source_type.toUpperCase()}</Badge>
                </td>
                <td className="max-w-0 truncate py-2.5 pr-3 text-muted-foreground" title={sourceLocation(camera)}>
                    {sourceLocation(camera)}
                </td>
                <td className="py-2 pl-2">
                    <div className="flex shrink-0 items-center justify-end gap-1">
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Live inspection for ${camera.name}`}
                            title="Live inspection"
                            aria-expanded={expanded}
                            aria-controls={expansionId}
                            onClick={() => onToggleLive(camera)}
                        >
                            <ScanEye aria-hidden="true" />
                        </Button>
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Edit ${camera.name}`}
                            title="Edit"
                            onClick={() => onEdit(camera)}
                        >
                            <Pencil aria-hidden="true" />
                        </Button>
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Delete ${camera.name}`}
                            title="Delete"
                            onClick={() => onDelete(camera)}
                        >
                            <Trash2 aria-hidden="true" />
                        </Button>
                        <Badge variant={statusVariant(camera.status)}>{camera.status}</Badge>
                    </div>
                </td>
            </tr>
            {expanded ? (
                <tr>
                    <td colSpan={5} id={expansionId} className="pb-4">
                        <CameraLiveExpansion camera={camera} />
                    </td>
                </tr>
            ) : null}
        </Fragment>
    );
}
