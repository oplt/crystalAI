import { useMutation } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { Button } from "@/components/ui/button";
import { useObjectUrl } from "../hooks/useObjectUrl";

export function TrainingPackageDownload({
    jobId,
    label = "Download export package",
    artifact = "package",
}: {
    jobId: string;
    label?: string;
    artifact?: "package" | "notebook";
}) {
    const download = useMutation({
        mutationFn: () =>
            artifact === "notebook"
                ? crystalApi.downloadTrainingNotebook(jobId)
                : crystalApi.downloadTrainingPackage(jobId),
    });
    const url = useObjectUrl(download.data);
    return (
        <div className="space-y-2">
            <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={download.isPending}
                onClick={() => download.mutate()}
            >
                {download.isPending ? "Downloading…" : label}
            </Button>
            {url ? (
                <a
                    className="content-link block"
                    href={url}
                    download={`training-${jobId}.${artifact === "notebook" ? "ipynb" : "zip"}`}
                >
                    {artifact === "notebook" ? "Save notebook" : "Save package"}
                </a>
            ) : null}
            {download.isError ? <p role="alert">Download failed. Try again.</p> : null}
        </div>
    );
}

export function TrainingNotebookDownload({ jobId }: { jobId: string }) {
    return <TrainingPackageDownload jobId={jobId} label="Download Colab notebook" artifact="notebook" />;
}
