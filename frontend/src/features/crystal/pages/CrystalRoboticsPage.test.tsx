import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CrystalRoboticsJob } from "@/api/crystal";
import CrystalRoboticsPage from "./CrystalRoboticsPage";

const api = vi.hoisted(() => ({
    listRoboticsConfigurations: vi.fn(),
    listRoboticsJobs: vi.fn(),
    createRoboticsJob: vi.fn(),
    cancelRoboticsJob: vi.fn(),
}));

vi.mock("@/api/crystal", () => ({ crystalApi: api }));

const activeJob: CrystalRoboticsJob = {
    id: "pick-job-1",
    configuration_id: "config-1",
    configuration_checksum: "a".repeat(64),
    status: "verifying",
    input: {
        configuration_id: "config-1",
        task: "simulation_pick",
        simulation_frame_id: "pick-session-1",
        object_label: "crystal_asymmetric_pyramid_v1",
        simulation_scene_id: "panda_table_pick_v1",
        simulation_seed: 23,
        timeout_seconds: 90,
    },
    evidence: [
        {
            stage: "verifying",
            occurred_at: "2026-12-26T10:00:00Z",
            summary: "Target followed the gripper after lift.",
            grasp_verified: true,
            object_attached: true,
            following_error_m: 0.005,
        },
    ],
    created_by_id: "user-1",
    created_at: "2026-12-26T09:59:00Z",
};

describe("CrystalRoboticsPage", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        api.listRoboticsConfigurations.mockResolvedValue([]);
        api.listRoboticsJobs.mockResolvedValue([activeJob]);
        api.cancelRoboticsJob.mockResolvedValue({ ...activeJob, status: "cancel_requested" });
    });

    it("shows active workflow evidence and sends cancellation for the selected job", async () => {
        const queryClient = new QueryClient({
            defaultOptions: { queries: { retry: false } },
        });
        render(
            <QueryClientProvider client={queryClient}>
                <MemoryRouter initialEntries={["/crystal/robotics"]}>
                    <CrystalRoboticsPage />
                </MemoryRouter>
            </QueryClientProvider>,
        );

        expect(await screen.findByText("Simulation robotics")).toBeInTheDocument();
        await waitFor(() => expect(api.listRoboticsJobs).toHaveBeenCalled());
        expect(await screen.findByText(/Target followed the gripper after lift/)).toBeInTheDocument();
        expect(screen.getByText("23")).toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

        await waitFor(() => expect(api.cancelRoboticsJob).toHaveBeenCalledWith("pick-job-1"));
        queryClient.clear();
    });

    it("uses the first loaded calibration when no selection was made", async () => {
        api.listRoboticsConfigurations.mockResolvedValue([
            { id: "config-1", name: "Approved camera", camera_id: "camera-1" },
        ]);
        api.createRoboticsJob.mockResolvedValue(activeJob);
        const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={queryClient}>
                <MemoryRouter initialEntries={["/crystal/robotics"]}>
                    <CrystalRoboticsPage />
                </MemoryRouter>
            </QueryClientProvider>,
        );

        fireEvent.click(await screen.findByRole("button", { name: "Queue simulation pick" }));
        await waitFor(() =>
            expect(api.createRoboticsJob).toHaveBeenCalledWith(
                expect.objectContaining({ configuration_id: "config-1" }),
            ),
        );
        queryClient.clear();
    });
});
