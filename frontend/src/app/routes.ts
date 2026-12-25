import { ROUTES } from "@/lib/routePaths";

export { ROUTES } from "@/lib/routePaths";


export const ADMIN_ROUTES = [
    ROUTES.admin,
    ROUTES.adminUsers,
    ROUTES.adminSettings,
    ROUTES.adminIntegrations,
    ROUTES.observability,
] as const;
