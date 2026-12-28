import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CrystalInspectionRuleDraft } from "../types";
import { createRuleDraft } from "../types/validation";
import CrystalInspectionPage from "./CrystalInspectionPage";

const mocks = vi.hoisted(() => ({ mutate: vi.fn() }));

vi.mock("../hooks/useCrystalModels", () => ({ useCrystalModels: () => ({}) }));
vi.mock("../hooks/useCrystalInspections", () => ({
    useCrystalInspectionWorkspace: () => ({
        activeInspectionId: null,
        statusQuery: {},
        evidenceQuery: {},
        createMutation: { isPending: false, error: null, mutate: mocks.mutate },
    }),
}));
vi.mock("../hooks/useObjectUrl", () => ({ useObjectUrl: () => undefined }));
vi.mock("../components/CrystalWorkspaceNav", () => ({ CrystalWorkspaceNav: () => null }));
vi.mock("../components/InspectionForm", () => ({
    InspectionForm: ({
        onFileChange,
        onVersionChange,
        onDraftsChange,
        onSubmit,
    }: {
        onFileChange: (file: File) => void;
        onVersionChange: (version: string) => void;
        onDraftsChange: (drafts: CrystalInspectionRuleDraft[]) => void;
        onSubmit: (event: React.FormEvent) => void;
    }) => (
        <form onSubmit={onSubmit}>
            <button type="button" onClick={() => onFileChange(new File(["image"], "image.png", { type: "image/png" }))}>
                Image
            </button>
            <button type="button" onClick={() => onVersionChange("version-1")}>
                Model A
            </button>
            <button type="button" onClick={() => onVersionChange("version-2")}>
                Model B
            </button>
            <button type="button" onClick={() => onDraftsChange([createRuleDraft()])}>
                Rules
            </button>
            <button type="submit">Submit</button>
        </form>
    ),
}));
vi.mock("../components/imageValidation", () => ({ validateInspectionImage: () => null }));

describe("CrystalInspectionPage idempotency key", () => {
    it("keeps the key for an unchanged retry and rotates it when the draft changes", () => {
        mocks.mutate.mockClear();
        render(
            <MemoryRouter>
                <CrystalInspectionPage />
            </MemoryRouter>,
        );
        fireEvent.click(screen.getByRole("button", { name: "Image" }));
        fireEvent.click(screen.getByRole("button", { name: "Model A" }));
        fireEvent.click(screen.getByRole("button", { name: "Submit" }));
        fireEvent.click(screen.getByRole("button", { name: "Submit" }));
        const firstKey = mocks.mutate.mock.calls[0][0].idempotencyKey;
        expect(mocks.mutate.mock.calls[1][0].idempotencyKey).toBe(firstKey);

        fireEvent.click(screen.getByRole("button", { name: "Model B" }));
        fireEvent.click(screen.getByRole("button", { name: "Submit" }));
        const modelKey = mocks.mutate.mock.calls[2][0].idempotencyKey;
        expect(modelKey).not.toBe(firstKey);

        fireEvent.click(screen.getByRole("button", { name: "Rules" }));
        fireEvent.click(screen.getByRole("button", { name: "Submit" }));
        const rulesKey = mocks.mutate.mock.calls[3][0].idempotencyKey;
        expect(rulesKey).not.toBe(modelKey);
        expect(mocks.mutate.mock.calls[3][0].rules).toHaveLength(1);

        fireEvent.click(screen.getByRole("button", { name: "Image" }));
        fireEvent.click(screen.getByRole("button", { name: "Submit" }));
        expect(mocks.mutate.mock.calls[4][0].idempotencyKey).not.toBe(rulesKey);
    });
});
