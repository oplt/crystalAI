import { useId, useRef, useState, type ReactNode } from "react";
import { useMutation, useQueryClient, type QueryKey } from "@tanstack/react-query";
import type { z } from "zod";
import { ApiError } from "@/lib/api";
import { ErrorState } from "@/components/Feedback";
import { ActionBar } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { crystalErrorPresentation } from "../utils";

function readFormValues(form: HTMLFormElement): Record<string, FormDataEntryValue> {
    const values = Object.fromEntries(new FormData(form));
    for (const input of form.querySelectorAll<HTMLInputElement>('input[type="file"]')) {
        if (input.name && input.files?.[0]) values[input.name] = input.files[0];
    }
    return values;
}

export function OperationForm<T, TResult>({
    schema,
    mutationFn,
    invalidate,
    label,
    children,
    disabled = false,
    onSuccess,
}: {
    schema: z.ZodType<T>;
    mutationFn: (input: T) => Promise<TResult>;
    invalidate: readonly QueryKey[];
    label: string;
    children: ReactNode;
    disabled?: boolean;
    onSuccess?: (result: TResult) => void;
}) {
    const client = useQueryClient();
    const formRef = useRef<HTMLFormElement>(null);
    const [validation, setValidation] = useState<string | null>(null);
    const [saved, setSaved] = useState(false);
    const mutation = useMutation({
        mutationFn,
        onSuccess: async (result) => {
            await Promise.all(invalidate.map((queryKey) => client.invalidateQueries({ queryKey })));
            formRef.current?.reset();
            setSaved(true);
            onSuccess?.(result);
        },
    });
    const forbidden = mutation.error instanceof ApiError && mutation.error.status === 403;
    const blocked = disabled || mutation.isPending || forbidden;
    const error = mutation.error ? crystalErrorPresentation(mutation.error, "Operation failed", "Try again.") : null;
    return (
        <form
            ref={formRef}
            aria-label={label}
            onSubmit={(event) => {
                event.preventDefault();
                if (mutation.isPending || forbidden || disabled) return;
                setSaved(false);
                const result = schema.safeParse(readFormValues(event.currentTarget));
                setValidation(result.success ? null : (result.error.issues[0]?.message ?? "Check the form."));
                if (result.success) mutation.mutate(result.data);
            }}
        >
            <fieldset disabled={blocked} className="space-y-4">
                {children}
                {validation ? (
                    <p role="alert" className="text-sm text-destructive">
                        {validation}
                    </p>
                ) : null}
                <ActionBar align="end">
                    <Button type="submit" disabled={blocked}>
                        {label}
                    </Button>
                </ActionBar>
            </fieldset>
            {mutation.isPending ? <p role="status">Saving…</p> : null}
            {saved ? <p role="status">Saved.</p> : null}
            {error ? <ErrorState title={error.title} description={error.description} /> : null}
        </form>
    );
}

export function cheTextField({
    name,
    label,
    ...props
}: { name: string; label: string } & Omit<React.ComponentProps<typeof Input>, "name">) {
    const id = useId();
    return (
        <Field>
            <FieldLabel htmlFor={id}>{label}</FieldLabel>
            <Input id={id} name={name} {...props} />
        </Field>
    );
}

export function RecordSelect({
    name,
    label,
    options,
    ...props
}: {
    name: string;
    label: string;
    options: { id: string; name: string }[];
} & Omit<React.ComponentProps<typeof NativeSelect>, "name">) {
    const id = useId();
    return (
        <Field>
            <FieldLabel htmlFor={id}>{label}</FieldLabel>
            <NativeSelect id={id} name={name} required {...props}>
                <option value="">Choose…</option>
                {options.map((item) => (
                    <option key={item.id} value={item.id}>
                        {item.name}
                    </option>
                ))}
            </NativeSelect>
        </Field>
    );
}

export function ResourceFields() {
    return (
        <>
            <TextField name="name" label="Name" required maxLength={128} />
            <TextField name="description" label="Description" maxLength={2000} />
        </>
    );
}
