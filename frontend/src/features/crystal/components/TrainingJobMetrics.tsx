import type { CrystalTrainingJob } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

function evaluationMetrics(job: CrystalTrainingJob) {
    if (job.evaluation_json && Object.keys(job.evaluation_json).length) return job.evaluation_json;
    const test = job.metrics_json.test;
    return test && typeof test === "object" && !Array.isArray(test) ? test : {};
}

export function TrainingJobMetrics({ job }: { job: CrystalTrainingJob }) {
    const evaluation = evaluationMetrics(job);
    const labels: Record<string, string> = {
        map50: "mAP50",
        map50_95: "mAP50–95",
        precision: "Precision",
        recall: "Recall",
        f1: "F1",
        macro_f1: "Macro F1",
        iou: "IoU",
        accuracy: "Accuracy",
    };
    const metrics = Object.entries(evaluation).filter(
        ([key, value]) => key in labels && typeof value === "number" && Number.isFinite(value),
    );
    return (
        <SectionCard title={job.provider === "local" ? "Held-out test metrics" : "Externally reported metrics"}>
            {metrics.length ? (
                <div className="space-y-3">
                    <Table aria-label="Evaluation metrics">
                        <TableHeader>
                            <TableRow>
                                <TableHead scope="col">Metric</TableHead>
                                <TableHead scope="col">Score</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {metrics.map(([key, value]) => (
                                <TableRow key={key}>
                                    <TableCell>{labels[key]}</TableCell>
                                    <TableCell>{(Number(value) * 100).toFixed(1)}%</TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                    {job.provider !== "local" ? (
                        <p className="text-sm text-muted-foreground">
                            These metrics were supplied with the imported model and are not independently verified.
                        </p>
                    ) : null}
                </div>
            ) : (
                <p className="text-sm text-muted-foreground">No held-out metrics recorded yet.</p>
            )}
        </SectionCard>
    );
}
