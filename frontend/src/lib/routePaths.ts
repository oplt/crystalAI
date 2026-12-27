/**
 * Canonical route contract for the browser application.
 *
 * Keeping path construction in one place prevents navigation links from
 * drifting away from the router and makes deep-link behavior easy to test.
 */
export const ROUTES = {
    home: "/",
    dashboard: "/dashboard",
    crystal: "/crystal",
    crystalCameras: "/crystal/cameras",
    crystalCamera: "/crystal/cameras/:cameraId",
    crystalModels: "/crystal/models",
    crystalInspectionNew: "/crystal/inspections/new",
    crystalInspection: "/crystal/inspections/:inspectionId",
    crystalHistory: "/crystal/history",
    crystalAnalytics: "/crystal/analytics",
    crystalRobotics: "/crystal/robotics",
    crystalStations: "/crystal/stations",
    crystalRecipes: "/crystal/recipes",
    crystalDeployments: "/crystal/deployments",
    crystalCalibrations: "/crystal/calibrations",
    crystalDatasets: "/crystal/datasets",
    crystalTraining: "/crystal/training",
    crystalIntegrations: "/crystal/integrations",
    observability: "/admin/observability",
    /** Legacy top-level observability URL; redirects into administration. */
    observabilityLegacy: "/observability",
    profile: "/profile",
    integrations: "/integrations",
    resetPassword: "/reset-password",
    verifyEmail: "/verify-email",
    admin: "/admin",
    adminUsers: "/admin/users",
    adminSettings: "/admin/settings",
    adminIntegrations: "/admin/integrations",
    appRedirect: "/app",
} as const;
