import {
    Activity,
    Bot,
    Camera,
    Database,
    Factory,
    History,
    LayoutDashboard,
    PackageOpen,
    Plug,
    Rocket,
    Ruler,
    ScanEye,
    ShieldCheck,
    TestTube2,
} from "lucide-react";

import { ROUTES } from "../routes";
import type { NavigationGroupId, NavigationItem } from "./types";

/**
 * Module navigation registry.
 *
 * Feature modules register their navigation metadata here instead of the
 * sidebar hardcoding a list of application features. Visibility is resolved at
 * runtime by `useNavigation` using the user role.
 */
export const NAVIGATION_REGISTRY: readonly NavigationItem[] = [
    {
        id: "overview",
        labelKey: "sidebar.overview",
        path: ROUTES.dashboard,
        icon: LayoutDashboard,
        group: "workspace",
        order: 10,
    },
    {
        id: "crystal",
        labelKey: "sidebar.crystal",
        path: ROUTES.crystal,
        icon: ScanEye,
        group: "workspace",
        order: 25,
        matchPrefixes: ["/crystal"],
        children: [
            {
                id: "live-monitoring",
                labelKey: "sidebar.liveMonitoring",
                path: ROUTES.crystalCameras,
                icon: Camera,
                group: "workspace",
                order: 10,
            },
            {
                id: "inspections",
                labelKey: "sidebar.inspections",
                path: ROUTES.crystalInspectionNew,
                icon: ScanEye,
                group: "workspace",
                order: 20,
            },
            {
                id: "stations",
                labelKey: "sidebar.stations",
                path: ROUTES.crystalStations,
                icon: Factory,
                group: "workspace",
                order: 30,
            },
            {
                id: "history",
                labelKey: "sidebar.history",
                path: ROUTES.crystalHistory,
                icon: History,
                group: "workspace",
                order: 40,
            },
            {
                id: "analytics",
                labelKey: "sidebar.analytics",
                path: ROUTES.crystalAnalytics,
                icon: Activity,
                group: "workspace",
                order: 45,
            },
            {
                id: "robotics",
                labelKey: "sidebar.robotics",
                path: ROUTES.crystalRobotics,
                icon: Bot,
                group: "workspace",
                order: 46,
            },
            {
                id: "industrial-integrations",
                labelKey: "sidebar.integrations",
                path: ROUTES.crystalIntegrations,
                icon: Plug,
                group: "workspace",
                order: 47,
            },
            {
                id: "vision-studio",
                labelKey: "sidebar.visionStudio",
                icon: PackageOpen,
                group: "workspace",
                order: 50,
                children: [
                    {
                        id: "datasets",
                        labelKey: "sidebar.datasets",
                        path: ROUTES.crystalDatasets,
                        icon: Database,
                        group: "workspace",
                        order: 10,
                    },
                    {
                        id: "models",
                        labelKey: "sidebar.models",
                        path: ROUTES.crystalModels,
                        icon: PackageOpen,
                        group: "workspace",
                        order: 20,
                    },
                    {
                        id: "training",
                        labelKey: "sidebar.training",
                        path: ROUTES.crystalTraining,
                        icon: TestTube2,
                        group: "workspace",
                        order: 30,
                    },
                    {
                        id: "recipes",
                        labelKey: "sidebar.recipes",
                        path: ROUTES.crystalRecipes,
                        icon: ScanEye,
                        group: "workspace",
                        order: 40,
                    },
                    {
                        id: "deployments",
                        labelKey: "sidebar.deployments",
                        path: ROUTES.crystalDeployments,
                        icon: Rocket,
                        group: "workspace",
                        order: 50,
                    },
                    {
                        id: "calibrations",
                        labelKey: "sidebar.calibrations",
                        path: ROUTES.crystalCalibrations,
                        icon: Ruler,
                        group: "workspace",
                        order: 60,
                    },
                ],
            },
        ],
    },
    {
        id: "administration",
        labelKey: "sidebar.administration",
        path: ROUTES.admin,
        icon: ShieldCheck,
        group: "management",
        adminOnly: true,
        matchPrefixes: ["/admin"],
        order: 20,
    },
];

export function navigationByGroup(group: NavigationGroupId): NavigationItem[] {
    return NAVIGATION_REGISTRY.filter((item) => item.group === group).sort((left, right) => left.order - right.order);
}
