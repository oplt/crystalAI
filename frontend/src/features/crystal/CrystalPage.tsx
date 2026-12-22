import { ScanEye } from "lucide-react";

import { EmptyState } from "@/components/Feedback";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";

export default function CrystalPage() {
    return (
        <PageShell width="default">
            <PageHeader title="Crystal" description="Crystal workspace." icon={<ScanEye aria-hidden="true" />} />
            <SectionCard title="Crystal" description="This feature is coming soon.">
                <EmptyState
                    icon={<ScanEye aria-hidden="true" />}
                    title="Crystal is coming soon"
                    description="Crystal content will appear here."
                />
            </SectionCard>
        </PageShell>
    );
}
