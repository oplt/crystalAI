import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { lazy, Suspense, type ComponentType, type LazyExoticComponent } from "react";
import { useEffect } from "react";
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ProtectedRoute } from "./ProtectedRoute";
import { useAuth } from "../features/identity/useAuth";
import AuthHomePage from "../features/identity/AuthHomePage";
import { ROUTES } from "./routes";
import { sendFrontendTelemetry } from "../lib/webVitals";

const AppLayout = lazy(() => import("./AppLayout").then((module) => ({ default: module.AppLayout })));
const DashboardPage = lazy(() => import("./dashboard/DashboardPage"));
const CrystalOverviewPage = lazy(() => import("../features/crystal/pages/CrystalOverviewPage"));
const CrystalCamerasPage = lazy(() => import("../features/crystal/pages/CrystalCamerasPage"));
const CrystalCameraInspectionPage = lazy(() => import("../features/crystal/pages/CrystalCameraInspectionPage"));
const CrystalModelsPage = lazy(() => import("../features/crystal/pages/CrystalModelsPage"));
const CrystalInspectionPage = lazy(() => import("../features/crystal/pages/CrystalInspectionPage"));
const CrystalHistoryPage = lazy(() => import("../features/crystal/pages/CrystalHistoryPage"));
const CrystalAnalyticsPage = lazy(() => import("../features/crystal/pages/CrystalAnalyticsPage"));
const CrystalRoboticsPage = lazy(() => import("../features/crystal/pages/CrystalRoboticsPage"));
const CrystalStationsPage = lazy(() => import("../features/crystal/pages/CrystalStationsPage"));
const CrystalRecipesPage = lazy(() => import("../features/crystal/pages/CrystalRecipesPage"));
const CrystalDeploymentsPage = lazy(() => import("../features/crystal/pages/CrystalDeploymentsPage"));
const CrystalCalibrationsPage = lazy(() => import("../features/crystal/pages/CrystalCalibrationsPage"));
const CrystalDatasetsPage = lazy(() => import("../features/crystal/pages/CrystalDatasetsPage"));
const CrystalTrainingPage = lazy(() => import("../features/crystal/pages/CrystalTrainingPage"));
const CrystalIndustrialIntegrationsPage = lazy(
    () => import("../features/crystal/pages/CrystalIndustrialIntegrationsPage"),
);
const IntegrationsPage = lazy(() => import("../features/integrations/IntegrationsPage"));
const ProfilePage = lazy(() => import("../features/identity/ProfilePage"));
const ObservabilityPage = lazy(() => import("../features/observability/ObservabilityPage"));
const ResetPasswordPage = lazy(() => import("../features/identity/ResetPasswordPage"));
const VerifyEmailPage = lazy(() => import("../features/identity/VerifyEmailPage"));
const AdminUsersPage = lazy(() => import("../features/admin/AdminUsersPage"));
const AdminSettingsPage = lazy(() => import("../features/admin/AdminSettingsPage"));

type ManagedRoute = {
    path: string;
    adminOnly?: boolean;
    Component: LazyExoticComponent<ComponentType>;
};

/** Nested AI Studio routes. */

/** Single source of truth for authenticated application routes. */
const MANAGED_ROUTES: ManagedRoute[] = [
    { path: ROUTES.dashboard, Component: DashboardPage },
    { path: ROUTES.crystal, Component: CrystalOverviewPage },
    { path: ROUTES.crystalCameras, Component: CrystalCamerasPage },
    { path: ROUTES.crystalCamera, Component: CrystalCameraInspectionPage },
    { path: ROUTES.crystalModels, Component: CrystalModelsPage },
    { path: ROUTES.crystalInspectionNew, Component: CrystalInspectionPage },
    { path: ROUTES.crystalInspection, Component: CrystalInspectionPage },
    { path: ROUTES.crystalHistory, Component: CrystalHistoryPage },
    { path: ROUTES.crystalAnalytics, Component: CrystalAnalyticsPage },
    { path: ROUTES.crystalRobotics, Component: CrystalRoboticsPage },
    { path: ROUTES.crystalStations, Component: CrystalStationsPage },
    { path: ROUTES.crystalRecipes, Component: CrystalRecipesPage },
    { path: ROUTES.crystalDeployments, Component: CrystalDeploymentsPage },
    { path: ROUTES.crystalCalibrations, Component: CrystalCalibrationsPage },
    { path: ROUTES.crystalDatasets, Component: CrystalDatasetsPage },
    { path: ROUTES.crystalTraining, Component: CrystalTrainingPage },
    { path: ROUTES.crystalIntegrations, Component: CrystalIndustrialIntegrationsPage },
    {
        path: ROUTES.observability,
        adminOnly: true,
        Component: ObservabilityPage,
    },
    { path: ROUTES.profile, Component: ProfilePage },
    { path: ROUTES.integrations, Component: IntegrationsPage },
    { path: ROUTES.admin, adminOnly: true, Component: AdminUsersPage },
    { path: ROUTES.adminUsers, adminOnly: true, Component: AdminUsersPage },
    {
        path: ROUTES.adminSettings,
        adminOnly: true,
        Component: AdminSettingsPage,
    },
    {
        path: ROUTES.adminIntegrations,
        adminOnly: true,
        Component: IntegrationsPage,
    },
];

function PageLoader() {
    return (
        <div className="flex flex-col gap-6 p-4 md:p-6">
            <Skeleton className="h-[170px] w-full rounded-lg" />
            <div className="flex flex-col gap-4 md:flex-row">
                <Skeleton className="h-[168px] min-w-0 flex-1 rounded-lg" />
                <Skeleton className="h-[168px] min-w-0 flex-1 rounded-lg" />
                <Skeleton className="h-[168px] min-w-0 flex-1 rounded-lg" />
            </div>
            <Skeleton className="h-[260px] w-full rounded-2xl" />
        </div>
    );
}

function SuspensePage({ children }: { children: React.ReactNode }) {
    return <Suspense fallback={<PageLoader />}>{children}</Suspense>;
}

function FrontendRouteTelemetry() {
    const location = useLocation();

    useEffect(() => {
        sendFrontendTelemetry({ event_type: "page_view" });
    }, [location.pathname]);

    return null;
}

function NotFoundPage() {
    return (
        <div className="flex gap-4 items-center p-8">
            <h1>Page not found</h1>
            <Button render={<Link to={ROUTES.home} />} nativeButton={false} type="button">
                Back to home
            </Button>
        </div>
    );
}

type AuthState = {
    isReady: boolean;
    isAuthenticated: boolean;
    authStatus: "initializing" | "authenticated" | "anonymous" | "unavailable";
    retryAuth: () => Promise<unknown>;
    isAdmin: boolean;
};

function ManagedRouteElement({ route, auth }: { route: ManagedRoute; auth: AuthState }) {
    const page = (
        <SuspensePage>
            <route.Component />
        </SuspensePage>
    );
    if (!route.adminOnly) return page;
    return (
        <ProtectedRoute
            isReady={auth.isReady}
            isAuthenticated={auth.isAuthenticated}
            authStatus={auth.authStatus}
            retryAuth={auth.retryAuth}
            isAdmin={auth.isAdmin}
            requireAdmin
        >
            {page}
        </ProtectedRoute>
    );
}

export function AppRouter() {
    const auth = useAuth();

    return (
        <BrowserRouter>
            <FrontendRouteTelemetry />
            <Routes>
                <Route path={ROUTES.home} element={<AuthHomePage />} />
                <Route
                    path={ROUTES.resetPassword}
                    element={
                        <SuspensePage>
                            <ResetPasswordPage />
                        </SuspensePage>
                    }
                />
                <Route
                    path={ROUTES.verifyEmail}
                    element={
                        <SuspensePage>
                            <VerifyEmailPage />
                        </SuspensePage>
                    }
                />

                <Route
                    element={
                        <ProtectedRoute
                            isReady={auth.isReady}
                            isAuthenticated={auth.isAuthenticated}
                            authStatus={auth.authStatus}
                            retryAuth={auth.retryAuth}
                        >
                            <Suspense fallback={<PageLoader />}>
                                <AppLayout />
                            </Suspense>
                        </ProtectedRoute>
                    }
                >
                    {MANAGED_ROUTES.map((route) => (
                        <Route
                            key={route.path}
                            path={route.path}
                            element={<ManagedRouteElement route={route} auth={auth} />}
                        />
                    ))}
                    <Route path={ROUTES.observabilityLegacy} element={<Navigate to={ROUTES.observability} replace />} />
                    <Route path={ROUTES.appRedirect} element={<Navigate to={ROUTES.dashboard} replace />} />
                </Route>

                <Route path="*" element={<NotFoundPage />} />
            </Routes>
        </BrowserRouter>
    );
}
