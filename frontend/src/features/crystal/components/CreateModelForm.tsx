import type { FormEvent } from "react";
import { ErrorState } from "@/components/Feedback";
import { ActionBar } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

type CreateModelFormProps = {
    name: string;
    taskType: string;
    description: string;
    onNameChange: (value: string) => void;
    onTaskTypeChange: (value: string) => void;
    onDescriptionChange: (value: string) => void;
    onSubmit: (event: FormEvent) => void;
    pending: boolean;
    error: string | null;
};

export function CreateModelForm(props: CreateModelFormProps) {
    const {
        name,
        taskType,
        description,
        onNameChange,
        onTaskTypeChange,
        onDescriptionChange,
        onSubmit,
        pending,
        error,
    } = props;
    return (
        <form onSubmit={onSubmit}>
            <FieldGroup>
                <FormGrid columns="2">
                    <Field>
                        <FieldLabel htmlFor="crystal-model-name">Model name</FieldLabel>
                        <Input
                            id="crystal-model-name"
                            value={name}
                            onChange={(event) => onNameChange(event.target.value)}
                            required
                        />
                    </Field>
                    <Field>
                        <FieldLabel htmlFor="crystal-model-task">Task type</FieldLabel>
                        <Input
                            id="crystal-model-task"
                            value={taskType}
                            onChange={(event) => onTaskTypeChange(event.target.value)}
                            required
                        />
                    </Field>
                </FormGrid>
                <Field>
                    <FieldLabel htmlFor="crystal-model-description">Description</FieldLabel>
                    <Textarea
                        id="crystal-model-description"
                        value={description}
                        onChange={(event) => onDescriptionChange(event.target.value)}
                    />
                </Field>
                {error ? <ErrorState title="Could not register model" description={error} /> : null}
                <ActionBar align="end">
                    <Button type="submit" disabled={pending || !name.trim() || !taskType.trim()}>
                        {pending ? "Registering…" : "Register model"}
                    </Button>
                </ActionBar>
            </FieldGroup>
        </form>
    );
}
