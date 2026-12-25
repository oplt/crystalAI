import type { FormEvent } from "react";
import type { CrystalCameraSourceType, CrystalStation } from "@/api/crystal";
import { ActionBar } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import type { CameraFormDraft } from "../cameraUtils";

type SourceKey = "path" | "device" | "url";

const sourcePresentation: Record<
    CrystalCameraSourceType,
    { label: string; placeholder: string; description: string; key: SourceKey }
> = {
    mp4: {
        label: "MP4 path",
        placeholder: "recordings/line-1.mp4",
        description: "The recorded video path is read by the standalone runtime.",
        key: "path",
    },
    usb: {
        label: "USB device",
        placeholder: "0",
        description: "Use a device index such as 0 or an OpenCV device path.",
        key: "device",
    },
    rtsp: {
        label: "RTSP URL",
        placeholder: "rtsp://camera.local/live",
        description: "Use an rtsp:// or rtsps:// stream URL.",
        key: "url",
    },
};

function SourceField({
    sourceType,
    value,
    onChange,
}: {
    sourceType: CrystalCameraSourceType;
    value: string;
    onChange: (key: SourceKey, value: string) => void;
}) {
    const presentation = sourcePresentation[sourceType];
    return (
        <Field>
            <FieldLabel htmlFor="camera-source-value">{presentation.label}</FieldLabel>
            <Input
                id="camera-source-value"
                value={value}
                onChange={(event) => onChange(presentation.key, event.target.value)}
                placeholder={presentation.placeholder}
                autoComplete="off"
                required
            />
            <FieldDescription>{presentation.description}</FieldDescription>
        </Field>
    );
}

type CameraFormProps = {
    draft: CameraFormDraft;
    stations: readonly CrystalStation[];
    onDraftChange: (draft: CameraFormDraft) => void;
    onSubmit: (event: FormEvent) => void;
    onCancel?: () => void;
    submitLabel: string;
    pending: boolean;
    error?: string | null;
};

export function CameraForm({
    draft,
    stations,
    onDraftChange,
    onSubmit,
    onCancel,
    submitLabel,
    pending,
    error,
}: CameraFormProps) {
    function update<Key extends keyof CameraFormDraft>(key: Key, value: CameraFormDraft[Key]) {
        onDraftChange({ ...draft, [key]: value });
    }
    const presentation = sourcePresentation[draft.sourceType];

    return (
        <form onSubmit={onSubmit}>
            <FormGrid columns="2">
                <Field>
                    <FieldLabel htmlFor="camera-name">Camera name</FieldLabel>
                    <Input
                        id="camera-name"
                        value={draft.name}
                        onChange={(event) => update("name", event.target.value)}
                        maxLength={128}
                        required
                    />
                </Field>
                <Field>
                    <FieldLabel htmlFor="camera-station">Station</FieldLabel>
                    <NativeSelect
                        id="camera-station"
                        value={draft.stationId}
                        onChange={(event) => update("stationId", event.target.value)}
                        required
                    >
                        <option value="">Select a station</option>
                        {stations.map((station) => (
                            <option key={station.id} value={station.id}>
                                {station.name}
                            </option>
                        ))}
                    </NativeSelect>
                </Field>
                <Field>
                    <FieldLabel htmlFor="camera-source-type">Source type</FieldLabel>
                    <NativeSelect
                        id="camera-source-type"
                        value={draft.sourceType}
                        onChange={(event) => update("sourceType", event.target.value as CrystalCameraSourceType)}
                    >
                        <option value="mp4">MP4 video</option>
                        <option value="usb">USB camera</option>
                        <option value="rtsp">RTSP stream</option>
                    </NativeSelect>
                </Field>
                <SourceField sourceType={draft.sourceType} value={draft[presentation.key]} onChange={update} />
            </FormGrid>
            {error ? (
                <p role="alert" className="mt-4 text-sm text-destructive-deep">
                    {error}
                </p>
            ) : null}
            <ActionBar className="mt-4">
                {onCancel ? (
                    <Button type="button" variant="outline" onClick={onCancel} disabled={pending}>
                        Cancel
                    </Button>
                ) : null}
                <Button type="submit" disabled={pending || !stations.length}>
                    {pending ? "Saving…" : submitLabel}
                </Button>
            </ActionBar>
        </form>
    );
}
