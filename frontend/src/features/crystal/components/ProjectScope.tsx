import type { CrystalProject } from "@/api/crystal";
import { NativeSelect } from "@/components/ui/native-select";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";

type ProjectScopeProps = {
    projects: readonly CrystalProject[];
    projectId: string;
    onProjectChange: (projectId: string) => void;
    disabled?: boolean;
    id?: string;
};

export function ProjectScope({
    projects,
    projectId,
    onProjectChange,
    disabled = false,
    id = "crystal-project-scope",
}: ProjectScopeProps) {
    return (
        <FieldGroup>
            <Field data-disabled={disabled || undefined}>
                <FieldLabel htmlFor={id}>Project</FieldLabel>
                <NativeSelect
                    id={id}
                    value={projectId}
                    disabled={disabled || !projects.length}
                    onChange={(event) => onProjectChange(event.target.value)}
                >
                    {!projects.length ? <option value="">No accessible projects</option> : null}
                    {projects.map((project) => (
                        <option key={project.id} value={project.id}>
                            {project.name}
                        </option>
                    ))}
                </NativeSelect>
                <FieldDescription>Inspection history and models are scoped to this project.</FieldDescription>
            </Field>
        </FieldGroup>
    );
}
