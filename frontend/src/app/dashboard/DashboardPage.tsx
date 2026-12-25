import { PageHeader, PageShell, Stack } from "../../components/PageLayout";
import CrystalOverviewPage from "@/features/crystal/pages/CrystalOverviewPage";

export default function DashboardPage() {
    return (
        <PageShell width="wide">
            <PageHeader title="Dashboard" description="Crystal industrial operations overview." />
            <Stack>
                <CrystalOverviewPage />
            </Stack>
        </PageShell>
    );
}
