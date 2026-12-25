import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { crystalApi, type CrystalOverview } from "@/api/crystal";

import CrystalPage from "./CrystalPage";

vi.mock("@/api/crystal", () => ({
    crystalApi: {
        overview: vi.fn(),
    },
}));

const overview: CrystalOverview = {
    project: null,
    projects: [{ id: "project-1", name: "Factory A" }],
    accessible_project_count: 1,
    modules: [
        { key: "stations", available: false },
        { key: "cameras", available: false },
    ],
};

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <CrystalPage />
        </QueryClientProvider>,
    );
}

describe("CrystalPage", () => {
    afterEach(() => vi.clearAllMocks());

    it("renders the project-scoped overview", async () => {
        vi.mocked(crystalApi.overview).mockResolvedValue(overview);

        renderPage();

        expect(await screen.findByRole("heading", { name: "Project scope" })).toBeInTheDocument();
        expect(screen.getByRole("option", { name: "Factory A" })).toBeInTheDocument();
        expect(screen.getByRole("heading", { name: "Inspection stations" })).toBeInTheDocument();
        expect(screen.getByText("0 of 2")).toBeInTheDocument();
        expect(crystalApi.overview).toHaveBeenCalledWith(undefined, expect.any(AbortSignal));
    });

    it("requests overview data for a selected authorized project", async () => {
        vi.mocked(crystalApi.overview).mockResolvedValue(overview);
        const user = userEvent.setup();

        renderPage();

        await screen.findByRole("heading", { name: "Project scope" });
        await user.selectOptions(screen.getByLabelText("Project"), "project-1");
        await waitFor(() => expect(crystalApi.overview).toHaveBeenCalledWith("project-1", expect.any(AbortSignal)));
    });

    it("shows an error with retry when the overview cannot be loaded", async () => {
        vi.mocked(crystalApi.overview).mockRejectedValue(new Error("Service unavailable"));

        renderPage();

        expect(await screen.findByRole("alert")).toHaveTextContent("Crystal overview unavailable");
        expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
    });
});
