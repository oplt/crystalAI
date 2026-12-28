import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { crystalApi, type CrystalInspectionResult, type CrystalInspectionStatus } from "@/api/crystal";
import { ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/routePaths";
import CrystalInspectionPage from "./CrystalInspectionPage";

vi.mock("../hooks/useCrystalModels", () => ({
    useCrystalModels: () => ({ data: [], isLoading: false, isError: false }),
}));
vi.mock("../hooks/useObjectUrl", () => ({ useObjectUrl: () => undefined }));
vi.mock("../components/CrystalWorkspaceNav", () => ({ CrystalWorkspaceNav: () => null }));
vi.mock("../components/InspectionDetailView", () => ({
    InspectionDetailView: ({
        workspace,
        status,
    }: {
        workspace: { activeInspectionId: string | null; resultQuery: { data?: CrystalInspectionResult } };
        status?: CrystalInspectionStatus;
    }) => (
        <div>
            <p>Detail ID: {workspace.activeInspectionId}</p>
            <p>Status: {status?.status ?? "loading"}</p>
            <p>Decision: {workspace.resultQuery.data?.decision ?? "pending"}</p>
        </div>
    ),
}));
vi.mock("../components/InspectionForm", () => ({
    InspectionForm: ({
        onFileChange,
        onVersionChange,
        onSubmit,
        error,
    }: {
        onFileChange: (file: File) => void;
        onVersionChange: (version: string) => void;
        onSubmit: (event: React.FormEvent) => void;
        error: string | null;
    }) => (
        <form onSubmit={onSubmit}>
            <button type="button" onClick={() => onFileChange(new File(["img"], "part.png", { type: "image/png" }))}>
                Choose file
            </button>
            <button type="button" onClick={() => onVersionChange("mv-1")}>
                Select model
            </button>
            <button type="submit">Run inspection</button>
            {error ? <p role="alert">{error}</p> : null}
        </form>
    ),
}));
vi.mock("../components/imageValidation", () => ({ validateInspectionImage: () => null }));

function RouteProbe() {
    const location = useLocation();
    const navigate = useNavigate();
    return (
        <div>
            <span data-testid="route-path">{location.pathname}</span>
            <button type="button" onClick={() => navigate(-1)}>
                Go back
            </button>
        </div>
    );
}

function mountAt(initialEntry: string) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[initialEntry]}>
                <RouteProbe />
                <Routes>
                    <Route path={ROUTES.crystalInspectionNew} element={<CrystalInspectionPage />} />
                    <Route path={ROUTES.crystalInspection} element={<CrystalInspectionPage />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

const persistedStatus: CrystalInspectionStatus = {
    id: "insp-42",
    status: "COMPLETED",
    decision: "PASS",
    model_version_id: "mv-1",
    created_at: "2026-12-28T07:00:00Z",
    updated_at: "2026-12-28T07:00:01Z",
    error_message: null,
} as CrystalInspectionStatus;

const persistedResult: CrystalInspectionResult = {
    inspection_id: "insp-42",
    decision: "PASS",
    summary: {},
    stages: [],
} as unknown as CrystalInspectionResult;

describe("CrystalInspectionPage URL recovery", () => {
    beforeEach(() => vi.restoreAllMocks());

    it("navigates to the detail URL on create, survives reload, and returns to the form on Back", async () => {
        vi.spyOn(crystalApi, "createInspection").mockResolvedValue(persistedStatus);
        vi.spyOn(crystalApi, "getInspection").mockResolvedValue(persistedStatus);
        vi.spyOn(crystalApi, "getInspectionResult").mockResolvedValue(persistedResult);
        vi.spyOn(crystalApi, "getInspectionEvidence").mockResolvedValue(new Blob(["ok"], { type: "image/png" }));

        const view = mountAt(ROUTES.crystalInspectionNew);
        fireEvent.click(screen.getByRole("button", { name: "Choose file" }));
        fireEvent.click(screen.getByRole("button", { name: "Select model" }));
        fireEvent.click(screen.getByRole("button", { name: "Run inspection" }));

        await waitFor(() => {
            expect(screen.getByTestId("route-path")).toHaveTextContent("/crystal/inspections/insp-42");
        });
        expect(await screen.findByText("Detail ID: insp-42")).toBeInTheDocument();
        expect(await screen.findByText("Status: COMPLETED")).toBeInTheDocument();
        expect(await screen.findByText("Decision: PASS")).toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "Go back" }));
        await waitFor(() => {
            expect(screen.getByTestId("route-path")).toHaveTextContent("/crystal/inspections/new");
        });
        expect(screen.getByRole("button", { name: "Run inspection" })).toBeInTheDocument();

        view.unmount();
        mountAt("/crystal/inspections/insp-42");
        expect(await screen.findByText("Detail ID: insp-42")).toBeInTheDocument();
        expect(await screen.findByText("Status: COMPLETED")).toBeInTheDocument();
        expect(await screen.findByText("Decision: PASS")).toBeInTheDocument();
    });

    it("stays on the new-inspection form and displays an error when creation fails", async () => {
        vi.spyOn(crystalApi, "createInspection").mockRejectedValue(
            new ApiError({ status: 409, detail: "Idempotency conflict", fieldErrors: {} }),
        );

        mountAt(ROUTES.crystalInspectionNew);
        fireEvent.click(screen.getByRole("button", { name: "Choose file" }));
        fireEvent.click(screen.getByRole("button", { name: "Select model" }));
        fireEvent.click(screen.getByRole("button", { name: "Run inspection" }));

        expect(await screen.findByRole("alert")).toHaveTextContent("Idempotency conflict");
        expect(screen.getByTestId("route-path")).toHaveTextContent("/crystal/inspections/new");
        expect(screen.getByRole("button", { name: "Run inspection" })).toBeInTheDocument();
    });
});
