import { Plus, Trash2 } from "lucide-react";
import type { CrystalInspectionRuleType } from "@/api/crystal";
import { ActionBar, Stack } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldGroup, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import type { CrystalInspectionRuleDraft } from "../types";

const ruleTypeLabels: Record<CrystalInspectionRuleType, string> = {
    object_presence: "Object presence",
    object_absence: "Object absence",
    object_count: "Object count",
    confidence_threshold: "Confidence threshold",
    max_defects: "Maximum defects",
    anomaly_threshold: "Anomaly threshold",
    mask_area_limit: "Maximum mask area",
    dimension_tolerance: "Dimension tolerance",
    text_validation: "Text validation",
};

const ruleTypes = Object.keys(ruleTypeLabels) as CrystalInspectionRuleType[];

type InspectionRulesFieldProps = {
    drafts: readonly CrystalInspectionRuleDraft[];
    onChange: (drafts: CrystalInspectionRuleDraft[]) => void;
    disabled?: boolean;
};

export function InspectionRulesField({ drafts, onChange, disabled = false }: InspectionRulesFieldProps) {
    function update(index: number, patch: Partial<CrystalInspectionRuleDraft>) {
        onChange(drafts.map((draft, itemIndex) => (itemIndex === index ? { ...draft, ...patch } : draft)));
    }
    return (
        <FieldGroup>
            <FieldSet disabled={disabled}>
                <FieldLegend>Inspection rules</FieldLegend>
                <FieldDescription>
                    Rules run sequentially. Add object, confidence, or defect-limit checks as needed.
                </FieldDescription>
                <Stack gap="md">
                    {drafts.map((draft, index) => {
                        const id = `crystal-rule-${index}`;
                        const usesLabel = draft.rule_type !== "max_defects";
                        const usesConfidence = draft.rule_type !== "max_defects";
                        return (
                            <FieldSet key={index} className="rounded-md border border-border p-3">
                                <FieldLegend>Rule {index + 1}</FieldLegend>
                                <Stack gap="sm">
                                    <FormGrid columns="2">
                                        <Field>
                                            <FieldLabel htmlFor={`${id}-type`}>Rule type</FieldLabel>
                                            <NativeSelect
                                                id={`${id}-type`}
                                                value={draft.rule_type}
                                                disabled={disabled}
                                                onChange={(event) =>
                                                    update(index, {
                                                        rule_type: event.target.value as CrystalInspectionRuleType,
                                                    })
                                                }
                                            >
                                                {ruleTypes.map((ruleType) => (
                                                    <option key={ruleType} value={ruleType}>
                                                        {ruleTypeLabels[ruleType]}
                                                    </option>
                                                ))}
                                            </NativeSelect>
                                        </Field>
                                        {usesLabel ? (
                                            <Field>
                                                <FieldLabel htmlFor={`${id}-label`}>Class label</FieldLabel>
                                                <Input
                                                    id={`${id}-label`}
                                                    value={draft.label}
                                                    disabled={disabled}
                                                    onChange={(event) => update(index, { label: event.target.value })}
                                                />
                                            </Field>
                                        ) : null}
                                        {usesConfidence ? (
                                            <Field>
                                                <FieldLabel htmlFor={`${id}-confidence`}>Minimum confidence</FieldLabel>
                                                <Input
                                                    id={`${id}-confidence`}
                                                    type="number"
                                                    min="0"
                                                    max="1"
                                                    step="0.01"
                                                    value={draft.min_confidence}
                                                    disabled={disabled}
                                                    onChange={(event) =>
                                                        update(index, { min_confidence: event.target.value })
                                                    }
                                                />
                                            </Field>
                                        ) : null}
                                        {draft.rule_type === "object_count" ? (
                                            <Field data-invalid={draft.expected_count === "" || undefined}>
                                                <FieldLabel htmlFor={`${id}-expected`}>Expected count</FieldLabel>
                                                <Input
                                                    id={`${id}-expected`}
                                                    type="number"
                                                    min="0"
                                                    step="1"
                                                    required
                                                    value={draft.expected_count}
                                                    disabled={disabled}
                                                    onChange={(event) =>
                                                        update(index, { expected_count: event.target.value })
                                                    }
                                                />
                                            </Field>
                                        ) : null}
                                        {draft.rule_type === "max_defects" ? (
                                            <Field data-invalid={draft.max_count === "" || undefined}>
                                                <FieldLabel htmlFor={`${id}-maximum`}>Maximum count</FieldLabel>
                                                <Input
                                                    id={`${id}-maximum`}
                                                    type="number"
                                                    min="0"
                                                    step="1"
                                                    required
                                                    value={draft.max_count}
                                                    disabled={disabled}
                                                    onChange={(event) =>
                                                        update(index, { max_count: event.target.value })
                                                    }
                                                />
                                            </Field>
                                        ) : null}
                                        {draft.rule_type === "anomaly_threshold" ? (
                                            <Field>
                                                <FieldLabel htmlFor={`${id}-anomaly`}>Maximum anomaly score</FieldLabel>
                                                <Input id={`${id}-anomaly`} type="number" min="0" step="0.01" value={draft.max_anomaly_score ?? ""} disabled={disabled} onChange={(event) => update(index, { max_anomaly_score: event.target.value })} />
                                            </Field>
                                        ) : null}
                                        {draft.rule_type === "mask_area_limit" ? (
                                            <Field>
                                                <FieldLabel htmlFor={`${id}-area`}>Maximum mask area (px)</FieldLabel>
                                                <Input id={`${id}-area`} type="number" min="0" step="1" value={draft.max_mask_area_px ?? ""} disabled={disabled} onChange={(event) => update(index, { max_mask_area_px: event.target.value })} />
                                            </Field>
                                        ) : null}
                                        {draft.rule_type === "dimension_tolerance" ? (
                                            <>
                                                <Field><FieldLabel htmlFor={`${id}-measurement`}>Measurement name</FieldLabel><Input id={`${id}-measurement`} value={draft.measurement_name ?? ""} disabled={disabled} onChange={(event) => update(index, { measurement_name: event.target.value })} /></Field>
                                                <Field><FieldLabel htmlFor={`${id}-nominal`}>Nominal</FieldLabel><Input id={`${id}-nominal`} type="number" step="any" value={draft.nominal ?? ""} disabled={disabled} onChange={(event) => update(index, { nominal: event.target.value })} /></Field>
                                                <Field><FieldLabel htmlFor={`${id}-tolerance`}>Tolerance</FieldLabel><Input id={`${id}-tolerance`} type="number" min="0" step="any" value={draft.tolerance ?? ""} disabled={disabled} onChange={(event) => update(index, { tolerance: event.target.value })} /></Field>
                                            </>
                                        ) : null}
                                        {draft.rule_type === "text_validation" ? (
                                            <>
                                                <Field><FieldLabel htmlFor={`${id}-text`}>Expected text</FieldLabel><Input id={`${id}-text`} value={draft.expected_text ?? ""} disabled={disabled} onChange={(event) => update(index, { expected_text: event.target.value })} /></Field>
                                                <Field><FieldLabel htmlFor={`${id}-pattern`}>Or regex pattern</FieldLabel><Input id={`${id}-pattern`} value={draft.text_pattern ?? ""} disabled={disabled} onChange={(event) => update(index, { text_pattern: event.target.value })} /></Field>
                                            </>
                                        ) : null}
                                        <Field>
                                            <FieldLabel htmlFor={`${id}-decision`}>Decision on failure</FieldLabel>
                                            <NativeSelect
                                                id={`${id}-decision`}
                                                value={draft.decision_on_fail}
                                                disabled={disabled}
                                                onChange={(event) =>
                                                    update(index, {
                                                        decision_on_fail: event.target.value as "FAIL" | "REVIEW",
                                                    })
                                                }
                                            >
                                                <option value="FAIL">FAIL</option>
                                                <option value="REVIEW">REVIEW</option>
                                            </NativeSelect>
                                        </Field>
                                    </FormGrid>
                                    <ActionBar align="end">
                                        <Button
                                            type="button"
                                            variant="ghost"
                                            size="sm"
                                            disabled={disabled}
                                            onClick={() =>
                                                onChange(drafts.filter((_item, itemIndex) => itemIndex !== index))
                                            }
                                        >
                                            <Trash2 data-icon="inline-start" />
                                            Remove rule
                                        </Button>
                                    </ActionBar>
                                </Stack>
                            </FieldSet>
                        );
                    })}
                    <ActionBar align="start">
                        <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={disabled || drafts.length >= 20}
                            onClick={() =>
                                onChange([
                                    ...drafts,
                                    {
                                        rule_type: "object_presence",
                                        label: "",
                                        min_confidence: "0.25",
                                        expected_count: "",
                                        max_count: "",
                                        decision_on_fail: "FAIL",
                                    },
                                ])
                            }
                        >
                            <Plus data-icon="inline-start" />
                            Add rule
                        </Button>
                    </ActionBar>
                </Stack>
            </FieldSet>
        </FieldGroup>
    );
}
