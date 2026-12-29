import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { useNavigation } from "./useNavigation";

function wrapper(initialPath: string) {
    return function Wrapper({ children }: { children: ReactNode }) {
        return <MemoryRouter initialEntries={[initialPath]}>{children}</MemoryRouter>;
    };
}

describe("useNavigation", () => {
    it("keeps workspace navigation items visible", () => {
        const { result } = renderHook(() => useNavigation(), { wrapper: wrapper("/dashboard") });

        const workspaceIds = result.current.workspace.map((item) => item.id);
        expect(workspaceIds).toContain("overview");
        expect(workspaceIds).toContain("live-monitoring");
        expect(workspaceIds).toContain("inspections");
    });

    it("marks overview active on the dashboard route", () => {
        const { result } = renderHook(() => useNavigation(), { wrapper: wrapper("/dashboard") });

        const overview = result.current.workspace.find((item) => item.id === "overview");
        expect(overview?.active).toBe(true);
    });
});
