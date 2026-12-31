export const MODEL_TASK_VALUES = ["object_detection", "anomaly", "classification", "segmentation"] as const;

export const MODEL_TASK_TYPES = [
    { id: "object_detection", name: "Object detection" },
    { id: "anomaly", name: "Anomaly detection" },
    { id: "classification", name: "Classification" },
    { id: "segmentation", name: "Binary segmentation" },
];

export function modelTaskTypeLabel(taskType: string): string {
    return MODEL_TASK_TYPES.find((option) => option.id === taskType)?.name ?? taskType.replaceAll("_", " ");
}
