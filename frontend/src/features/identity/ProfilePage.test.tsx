import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProfilePage from "./ProfilePage";
import { useProfileView } from "./useProfileView";

vi.mock("../../app/SettingsTabs", () => ({ SettingsTabs: () => null }));

vi.mock("./ProfileSections", () => ({
    ProfileSummary: () => <div>Profile summary</div>,
    SessionsSection: () => <div>Sessions section</div>,
}));
vi.mock("./useProfileView", () => ({ useProfileView: vi.fn() }));


describe("ProfilePage", () => {
    beforeEach(() => {
        vi.mocked(useProfileView).mockReturnValue({
            userQuery: { isLoading: false, isError: false, data: { id: "user-1" } },
            profileQuery: { isLoading: false, isError: false, data: {} },
        } as ReturnType<typeof useProfileView>);
    });

    it("renders profile summary and sessions", () => {
        render(
            <MemoryRouter initialEntries={["/profile"]}>
                <ProfilePage />
            </MemoryRouter>,
        );

        expect(screen.getByText("Profile summary")).toBeInTheDocument();
        expect(screen.getByText("Sessions section")).toBeInTheDocument();
    });
});
