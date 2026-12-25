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
    it("keeps Crystal visible in the workspace menu", () => {
        const { result } = renderHook(() => useNavigation(), { wrapper: wrapper("/dashboard") });

        expect(result.current.workspace.map((item) => item.id)).toContain("crystal");
        expect(result.current.visiblePaths.has("/crystal")).toBe(true);
    });

    it("marks Crystal active on its route", () => {
        const { result } = renderHook(() => useNavigation(), { wrapper: wrapper("/crystal") });

        expect(result.current.workspace.find((item) => item.id === "crystal")?.active).toBe(true);
        expect(result.current.activeLabel).toBe("Crystal");
    });
});
