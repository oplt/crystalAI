import { useMutation } from "@tanstack/react-query";
import { crystalApi } from "@/api/crystal";
import { Button } from "@/components/ui/button";
import { useObjectUrl } from "../hooks/useObjectUrl";

export function TrainingPackageDownload({ jobId }: { jobId: string }) {
    const download = useMutation({ mutationFn: () => crystalApi.downloadTrainingPackage(jobId) });
    const url = useObjectUrl(download.data);
    return (
        <div>
            <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={download.isPending}
                onClick={() => download.mutate()}
            >
                {download.isPending ? "Downloading…" : "Download export package"}
            </Button>
            {url ? (
                <a href={url} download={`training-${jobId}.zip`}>
                    Save package
                </a>
            ) : null}
            {download.isError ? <p role="alert">Package download failed. Try again.</p> : null}
        </div>
    );
}
