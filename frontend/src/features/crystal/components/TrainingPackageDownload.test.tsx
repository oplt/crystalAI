import { render, screen, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import { crystalApi } from "@/api/crystal";
import { TrainingNotebookDownload, TrainingPackageDownload } from "./TrainingPackageDownload";

vi.mock("@/api/crystal", () => ({
    crystalApi: { downloadTrainingPackage: vi.fn(), downloadTrainingNotebook: vi.fn() },
}));
beforeEach(() => {
    vi.clearAllMocks();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:package") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
});
function mount() {
    return render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
            <TrainingPackageDownload jobId="job" />
        </QueryClientProvider>,
    );
}
it("downloads through the authenticated API and offers the resulting blob", async () => {
    vi.mocked(crystalApi.downloadTrainingPackage).mockResolvedValue(new Blob(["zip"]));
    const view = mount();
    fireEvent.click(screen.getByRole("button", { name: "Download export package" }));
    expect(await screen.findByRole("link", { name: "Save package" })).toHaveAttribute("href", "blob:package");
    expect(crystalApi.downloadTrainingPackage).toHaveBeenCalledWith("job");
    view.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:package");
});
it("shows download failures without creating a save link", async () => {
    vi.mocked(crystalApi.downloadTrainingPackage).mockRejectedValue(new Error("unauthorized"));
    mount();
    fireEvent.click(screen.getByRole("button", { name: "Download export package" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Download failed");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
});

it("downloads the Colab notebook through the authenticated API", async () => {
    vi.mocked(crystalApi.downloadTrainingNotebook).mockResolvedValue(new Blob(["{}"]));
    render(
        <QueryClientProvider client={new QueryClient()}>
            <TrainingNotebookDownload jobId="job" />
        </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Download Colab notebook" }));
    expect(await screen.findByRole("link", { name: "Save notebook" })).toHaveAttribute(
        "download",
        "training-job.ipynb",
    );
    expect(crystalApi.downloadTrainingNotebook).toHaveBeenCalledWith("job");
});
