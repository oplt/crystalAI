import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Workflow } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, ResourceFields } from "../configuration/OperationForm";
import { resourceSchema } from "../configuration/validation";
import { RecipeVersions } from "../configuration/RecipeVersions";
import { ResourceBoundary, ResourceList, ResourcePage } from "../configuration/ResourceView";

export default function CrystalRecipesPage() {
    const [selected, setSelected] = useState("");
    const recipes = useQuery({
        queryKey: queryKeys.crystal.recipes,
        queryFn: ({ signal }) => crystalApi.listRecipes(signal),
    });
    const activeId = recipes.data?.some((item) => item.id === selected) ? selected : (recipes.data?.[0]?.id ?? "");
    return (
        <ResourcePage
            title="Inspection recipes"
            description="Create an immutable version, publish it, then activate it on a station."
            icon={Workflow}
        >
            <ResourceBoundary query={recipes}>
                <ResponsiveCardGrid columns={2}>
                    <SectionCard title="Create recipe">
                        <OperationForm
                            schema={resourceSchema}
                            mutationFn={crystalApi.createRecipe}
                            invalidate={[queryKeys.crystal.recipes]}
                            label="Create recipe"
                            onSuccess={(recipe) => setSelected(recipe.id)}
                        >
                            <ResourceFields />
                        </OperationForm>
                    </SectionCard>
                    <SectionCard title="Recipes">
                        <ResourceList
                            items={recipes.data ?? []}
                            render={(recipe) => (
                                <p>
                                    {recipe.name} — {recipe.status}
                                </p>
                            )}
                        />
                        <RecordSelect
                            name="recipe"
                            label="Recipe to configure"
                            options={recipes.data ?? []}
                            value={activeId}
                            onChange={(event) => setSelected(event.target.value)}
                        />
                    </SectionCard>
                </ResponsiveCardGrid>
                {activeId ? <RecipeVersions key={activeId} recipeId={activeId} /> : null}
            </ResourceBoundary>
        </ResourcePage>
    );
}
