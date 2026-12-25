import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { CrystalWorkspaceNav } from "./CrystalWorkspaceNav";

describe("Crystal workspace camera navigation", () => {
    it("links to camera management and marks the active section", () => {
        render(
            <MemoryRouter initialEntries={["/crystal/cameras"]}>
                <CrystalWorkspaceNav />
            </MemoryRouter>,
        );

        const camerasLink = screen.getByRole("button", { name: "Cameras" });
        expect(camerasLink).toHaveAttribute("href", "/crystal/cameras");
        expect(camerasLink).toHaveAttribute("aria-current", "page");
    });
});
