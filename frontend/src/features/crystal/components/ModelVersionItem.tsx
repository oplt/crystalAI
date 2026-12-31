import { useState } from "react";
import { Trash2 } from "lucide-react";
import type { CrystalModelVersion } from "@/api/crystal";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export type VersionAction = "validate" | "approve" | "delete";

const STATUS: Record<string, { label: string; hint: string }> = {
    converting: {
        label: "Converting to ONNX",
        hint: "The checkpoint is being converted by the isolated worker.",
    },
    conversion_failed: {
        label: "Conversion failed",
        hint: "Upload a supported Ultralytics YOLO checkpoint as a new version.",
    },
    uploaded: { label: "Uploaded", hint: "Next step: validate the file." },
    validating: {
        label: "Validating",
        hint: "Validation is in progress. Retry if an earlier validation was interrupted.",
    },
    rejected: { label: "Failed validation", hint: "Upload a fixed file as a new version, or validate again." },
    ready: { label: "Ready for approval", hint: "Passed validation. Next step: approve it." },
    approved: { label: "Approved", hint: "Cleared for use." },
    archived: { label: "Archived", hint: "No further actions." },
};

type Props = {
    version: CrystalModelVersion;
    pending: boolean;
    busy: boolean;
    onAction: (action: VersionAction) => void;
};

export function ModelVersionItem({ version, pending, busy, onAction }: Props) {
    const [confirm, setConfirm] = useState(false);
    const status = STATUS[version.status] ?? { label: version.status, hint: "" };
    const variant = { approved: "success", rejected: "destructive" } as const;
    const badge =
        version.status === "approved" || version.status === "rejected" ? variant[version.status] : "secondary";
    function action(action: VersionAction, label: string) {
        return (
            <Button type="button" size="sm" disabled={pending} onClick={() => onAction(action)}>
                {busy ? "Working…" : label}
            </Button>
        );
    }
    return (
        <li className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">Version {version.version}</span>
                    <Badge variant={badge}>{status.label}</Badge>
                </div>
                <p className="text-sm text-muted-foreground">{status.hint}</p>
                {version.validation_error ? (
                    <p className="text-sm break-words text-destructive-deep">{version.validation_error}</p>
                ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
                {["uploaded", "rejected", "validating"].includes(version.status)
                    ? action("validate", version.status === "validating" ? "Retry validation" : "Validate")
                    : null}
                {version.status === "ready" ? action("approve", "Approve") : null}
                {confirm ? (
                    <>
                        <span className="text-sm">Delete this version?</span>
                        <Button
                            type="button"
                            size="sm"
                            variant="destructive"
                            disabled={pending}
                            onClick={() => onAction("delete")}
                        >
                            {busy ? "Working…" : "Confirm delete"}
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={pending}
                            onClick={() => setConfirm(false)}
                        >
                            Keep
                        </Button>
                    </>
                ) : (
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        aria-label={`Delete version ${version.version}`}
                        title="Delete version"
                        disabled={pending}
                        onClick={() => setConfirm(true)}
                    >
                        <Trash2 aria-hidden="true" />
                    </Button>
                )}
            </div>
        </li>
    );
}
