import { Camera, Pencil, ScanEye, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import type { CrystalCamera } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ROUTES } from "@/lib/routePaths";

function cameraPath(cameraId: string): string {
    return ROUTES.crystalCamera.replace(":cameraId", encodeURIComponent(cameraId));
}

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

type CameraCardProps = {
    camera: CrystalCamera;
    onEdit: (camera: CrystalCamera) => void;
    onDelete: (camera: CrystalCamera) => void;
};

export function CameraCard({ camera, onEdit, onDelete }: CameraCardProps) {
    return (
        <SectionCard
            compact
            title={camera.name}
            titleAs="h3"
            action={<Badge variant={statusVariant(camera.status)}>{camera.status}</Badge>}
        >
            <div className="flex min-w-0 flex-col gap-3">
                <div className="flex min-w-0 items-start gap-2 text-sm text-muted-foreground">
                    <Camera className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    <div className="min-w-0">
                        <p className="break-words">{sourceLocation(camera)}</p>
                        <p>Station {camera.station_id}</p>
                    </div>
                </div>
                <div className="flex flex-wrap gap-2">
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        render={<Link to={cameraPath(camera.id)} />}
                        nativeButton={false}
                    >
                        <ScanEye aria-hidden="true" />
                        Live inspection
                    </Button>
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-label={`Edit ${camera.name}`}
                        onClick={() => onEdit(camera)}
                    >
                        <Pencil aria-hidden="true" />
                        Edit
                    </Button>
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-label={`Delete ${camera.name}`}
                        onClick={() => onDelete(camera)}
                    >
                        <Trash2 aria-hidden="true" />
                        Delete
                    </Button>
                </div>
            </div>
        </SectionCard>
    );
}
