import { Link, useLocation } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { ROUTES } from "@/lib/routePaths";

const links = [
    { to: ROUTES.crystal, label: "Overview", match: "/crystal" },
    { to: ROUTES.crystalInspectionNew, label: "New inspection", match: "/crystal/inspections/new" },
    { to: ROUTES.crystalHistory, label: "History", match: "/crystal/history" },
    { to: ROUTES.crystalAnalytics, label: "Analytics", match: "/crystal/analytics" },
    { to: ROUTES.crystalRobotics, label: "Robotics", match: "/crystal/robotics" },
    { to: ROUTES.crystalModels, label: "Models", match: "/crystal/models" },
    { to: ROUTES.crystalStations, label: "Stations", match: "/crystal/stations" },
    { to: ROUTES.crystalCameras, label: "Cameras", match: "/crystal/cameras" },
    { to: ROUTES.crystalRecipes, label: "Recipes", match: "/crystal/recipes" },
    { to: ROUTES.crystalDeployments, label: "Deployments", match: "/crystal/deployments" },
    { to: ROUTES.crystalDatasets, label: "Datasets", match: "/crystal/datasets" },
    { to: ROUTES.crystalTraining, label: "Training", match: "/crystal/training" },
    { to: ROUTES.crystalIntegrations, label: "Industrial", match: "/crystal/integrations" },
] as const;

export function CrystalWorkspaceNav() {
    const { pathname } = useLocation();
    return (
        <nav aria-label="Crystal workspace" className="flex min-w-0 flex-wrap gap-2">
            {links.map((link) => {
                const active = link.match === "/crystal" ? pathname === "/crystal" : pathname.startsWith(link.match);
                return (
                    <Button
                        key={link.to}
                        type="button"
                        variant={active ? "default" : "outline"}
                        size="sm"
                        render={<Link to={link.to} aria-current={active ? "page" : undefined} />}
                        nativeButton={false}
                    >
                        {link.label}
                    </Button>
                );
            })}
        </nav>
    );
}
