export function classificationNames(signature: unknown): string[] {
    if (!isRecord(signature)) return [];
    const names = signature.class_names;
    if (validNames(names)) return names;
    const count = signature.num_classes;
    return typeof count === "number" && Number.isInteger(count) && count > 0
        ? Array.from({ length: count }, (_value, index) => `class_${index}`)
        : [];
}

export function selectedTask(
    selected:
        | {
              model: { task_type: string };
              version: { metadata_json: Record<string, unknown> };
          }
        | undefined,
): unknown {
    return selected?.version.metadata_json.task ?? selected?.model.task_type ?? "object_detection";
}

export function recipeRule(
    task: unknown,
    values: {
        max_defects?: number;
        max_anomaly_score?: number;
        max_mask_area_px?: number;
        expected_class?: string;
    },
) {
    if (task === "anomaly") {
        return [{ rule_type: "anomaly_threshold" as const, max_anomaly_score: values.max_anomaly_score ?? 0.5 }];
    }
    if (task === "segmentation") {
        return [{ rule_type: "mask_area_limit" as const, max_mask_area_px: values.max_mask_area_px ?? 0 }];
    }
    if (task === "classification") {
        return [{ rule_type: "object_presence" as const, label: values.expected_class ?? "" }];
    }
    return [{ rule_type: "max_defects" as const, max_count: values.max_defects ?? 0 }];
}

export function modelFormDisabled(models: {
    isLoading: boolean;
    isError: boolean;
    approvedVersions: unknown[];
}): boolean {
    return models.isLoading || models.isError || models.approvedVersions.length === 0;
}

function validNames(value: unknown): value is string[] {
    return Array.isArray(value) && value.length > 0 && value.every((name) => typeof name === "string");
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === "object" && value !== null && !Array.isArray(value);
}
