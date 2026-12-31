import type { FormEvent } from "react";
import { ActionBar } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Field, FieldLabel } from "@/components/ui/field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import type { StationFormDraft } from "../stationUtils";

const statusOptions = [
    { value: "active", label: "Active" },
    { value: "inactive", label: "Inactive" },
    { value: "maintenance", label: "Maintenance" },
];

type StationFormSectionProps = {
    editing: boolean;
    draft: StationFormDraft;
    onDraftChange: (draft: StationFormDraft) => void;
    onSubmit: (event: FormEvent) => void;
    onCancel: () => void;
    pending: boolean;
    error?: string | null;
};

export function StationFormSection({
    editing,
    draft,
    onDraftChange,
    onSubmit,
    onCancel,
    pending,
    error,
}: StationFormSectionProps) {
    function update<Key extends keyof StationFormDraft>(key: Key, value: StationFormDraft[Key]) {
        onDraftChange({ ...draft, [key]: value });
    }
    return (
        <form onSubmit={onSubmit}>
            <FormGrid columns="1">
                <Field>
                    <FieldLabel htmlFor="station-name">Name</FieldLabel>
                    <Input
                        id="station-name"
                        value={draft.name}
                        onChange={(event) => update("name", event.target.value)}
                        maxLength={128}
                        required
                    />
                </Field>
                <Field>
                    <FieldLabel htmlFor="station-location">Location</FieldLabel>
                    <Input
                        id="station-location"
                        value={draft.location}
                        onChange={(event) => update("location", event.target.value)}
                        maxLength={255}
                    />
                </Field>
                <Field>
                    <FieldLabel htmlFor="station-description">Description</FieldLabel>
                    <Textarea
                        id="station-description"
                        value={draft.description}
                        onChange={(event) => update("description", event.target.value)}
                        maxLength={2000}
                    />
                </Field>
                {editing ? (
                    <Field>
                        <FieldLabel htmlFor="station-status">Status</FieldLabel>
                        <NativeSelect
                            id="station-status"
                            value={draft.status}
                            onChange={(event) => update("status", event.target.value)}
                        >
                            {statusOptions.map((option) => (
                                <option key={option.value} value={option.value}>
                                    {option.label}
                                </option>
                            ))}
                        </NativeSelect>
                    </Field>
                ) : null}
            </FormGrid>
            {error ? (
                <p role="alert" className="mt-4 text-sm text-destructive-deep">
                    {error}
                </p>
            ) : null}
            <ActionBar className="mt-4">
                <Button type="button" variant="outline" onClick={onCancel} disabled={pending}>
                    Cancel
                </Button>
                <Button type="submit" disabled={pending}>
                    {pending ? "Saving…" : editing ? "Save changes" : "Create station"}
                </Button>
            </ActionBar>
        </form>
    );
}

type StationFormDialogProps = StationFormSectionProps & {
    open: boolean;
    onOpenChange: (open: boolean) => void;
};

export function StationFormDialog({ open, onOpenChange, pending, editing, ...formProps }: StationFormDialogProps) {
    return (
        <Dialog
            open={open}
            onOpenChange={(next) => {
                if (!next && pending) return;
                onOpenChange(next);
            }}
        >
            <DialogContent className="sm:max-w-xl">
                <DialogHeader>
                    <DialogTitle>{editing ? "Edit station" : "Add station"}</DialogTitle>
                    <DialogDescription>
                        Stations define production checkpoints for cameras, recipes, and deployments.
                    </DialogDescription>
                </DialogHeader>
                <StationFormSection editing={editing} pending={pending} {...formProps} />
            </DialogContent>
        </Dialog>
    );
}
