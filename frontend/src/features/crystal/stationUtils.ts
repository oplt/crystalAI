import { z } from "zod";
import type { CrystalStation } from "@/api/crystal";

export type StationFormDraft = {
    name: string;
    location: string;
    description: string;
    status: string;
};

export const emptyStationDraft: StationFormDraft = {
    name: "",
    location: "",
    description: "",
    status: "active",
};

export function stationDraftFromStation(station: CrystalStation): StationFormDraft {
    return {
        name: station.name,
        location: station.location ?? "",
        description: station.description ?? "",
        status: station.status,
    };
}

export const stationSchema = z.object({
    name: z.string().trim().min(1, "Name is required.").max(128),
    location: z.string().trim().max(255),
    description: z.string().trim().max(2000),
    status: z.enum(["active", "inactive", "maintenance"]),
});
