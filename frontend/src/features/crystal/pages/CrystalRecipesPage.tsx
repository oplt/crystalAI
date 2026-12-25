import { useQuery } from "@tanstack/react-query";
import { Workflow } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

export default function CrystalRecipesPage() {
    const recipes = useQuery({
        queryKey: ["crystal", "recipes"],
        queryFn: ({ signal }) => crystalApi.listRecipes(undefined, signal),
    });
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader title="Inspection recipes" description="Configure independent immutable inspection recipes." icon={<Workflow aria-hidden="true" />} />
                <QueryBoundary isLoading={recipes.isLoading} isError={recipes.isError} error={recipes.error} errorTitle="Recipes unavailable" onRetry={() => void recipes.refetch()} loadingFallback={<LoadingState label="Loading recipes" />}>
                    {recipes.data?.length ? (
                        <SectionCard title="Recipes">
                            {recipes.data.map((recipe) => <p key={recipe.id} className="text-sm">{recipe.name} - {recipe.status}</p>)}
                        </SectionCard>
                    ) : <EmptyState icon={<Workflow aria-hidden="true" />} title="No recipes" description="Create a recipe to begin." />}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
