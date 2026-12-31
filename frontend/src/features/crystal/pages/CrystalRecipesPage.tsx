import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Plus, Save, Trash2, FileUp, Workflow, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { z } from "zod";
import { crystalApi, type CrystalRecipe, type CrystalRecipeVersion } from "@/api/crystal";
import { PageShell, Stack } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { queryKeys } from "@/lib/queryKeys";
import { crystalErrorPresentation } from "../utils";
import { useCrystalModels } from "../hooks/useCrystalModels";

type RecipeRow = {
    recipe: CrystalRecipe;
    version: CrystalRecipeVersion | null;
    modelName: string;
    maxDefects: number | null;
};

function extractMaxDefects(version: CrystalRecipeVersion | null): number | null {
    const rules = version?.rules_json ?? [];
    for (const rule of rules) {
        if (rule.rule_type === "max_defects" && rule.max_count !== null && rule.max_count !== undefined) {
            return rule.max_count;
        }
    }
    return null;
}

function useRecipeRows() {
    const recipesQuery = useQuery({
        queryKey: queryKeys.crystal.recipes,
        queryFn: ({ signal }) => crystalApi.listRecipes(signal),
    });
    const recipes = recipesQuery.data ?? [];
    const recipeIds = recipes.map((r) => r.id).sort().join(",");
    const versionsQueries = useQuery({
        queryKey: [...queryKeys.crystal.recipes, "all-versions", recipeIds],
        queryFn: async ({ signal }) => {
            // Fetch fresh recipe list inside the query to avoid stale closures
            const freshRecipes = await crystalApi.listRecipes(signal);
            const results = await Promise.all(
                freshRecipes.map(async (recipe) => {
                    try {
                        const versions = await crystalApi.listRecipeVersions(recipe.id, signal);
                        const published = versions.filter((v) => v.status === "published");
                        const latest = published.sort((a, b) =>
                            b.created_at.localeCompare(a.created_at),
                        )[0] ?? null;
                        return { recipeId: recipe.id, version: latest };
                    } catch {
                        return { recipeId: recipe.id, version: null };
                    }
                }),
            );
            return results;
        },
        enabled: recipes.length > 0,
    });
    const models = useCrystalModels();

    const versionMap = new Map(versionsQueries.data?.map((v) => [v.recipeId, v.version]) ?? []);
    const modelMap = new Map(models.approvedVersions.map(({ model, version }) => [version.id, model.name]));

    const rows: RecipeRow[] = recipes.map((recipe) => {
        const version = versionMap.get(recipe.id) ?? null;
        const modelName = version ? (modelMap.get(version.model_version_id) ?? version.model_version_id) : "—";
        return {
            recipe,
            version,
            modelName,
            maxDefects: extractMaxDefects(version),
        };
    });

    return { recipesQuery, versionsQuery: versionsQueries, models, rows };
}

function NewRecipeRow({ onSave, onCancel }: { onSave: () => void; onCancel: () => void }) {
    const [name, setName] = useState("");
    const [description, setDescription] = useState("");
    const queryClient = useQueryClient();
    const createMutation = useMutation({
        mutationFn: () => crystalApi.createRecipe({ name, description: description || null }),
        onSuccess: () => {
            toast.success("Recipe created");
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.recipes });
            onSave();
        },
        onError: (error) => {
            toast.error(error instanceof Error ? error.message : "Failed to create recipe");
        },
    });
    return (
        <tr className="border-b bg-muted/30">
            <td className="p-2">
                <Input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Recipe name"
                    className="h-8"
                    autoFocus
                />
            </td>
            <td className="p-2">
                <Input
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    placeholder="Description"
                    className="h-8"
                />
            </td>
            <td className="p-2 text-sm text-muted-foreground">—</td>
            <td className="p-2 text-sm text-muted-foreground">—</td>
            <td className="p-2 text-sm text-muted-foreground">—</td>
            <td className="p-2">
                <div className="flex gap-1">
                    <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => createMutation.mutate()}
                        disabled={!name.trim() || createMutation.isPending}
                        title="Save recipe"
                    >
                        {createMutation.isPending ? (
                            <Loader2 className="size-4 animate-spin" />
                        ) : (
                            <Save className="size-4" />
                        )}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={onCancel} title="Cancel">
                        ✕
                    </Button>
                </div>
            </td>
        </tr>
    );
}

function RecipeRowActions({ row }: { row: RecipeRow }) {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const deleteMutation = useMutation({
        mutationFn: () => crystalApi.deleteRecipe(row.recipe.id),
        onSuccess: () => {
            toast.success("Recipe deleted");
            queryClient.invalidateQueries({ queryKey: queryKeys.crystal.recipes });
        },
        onError: (error) => {
            const message = error instanceof Error ? error.message : "Failed to delete recipe";
            toast.error(message);
        },
    });

    const handleInspect = (event: React.ChangeEvent<HTMLInputElement>) => {
        const file = event.target.files?.[0];
        if (!file || !row.version) return;
        crystalApi
            .testRecipeVersion(row.version.id, file)
            .then((inspection) => navigate(`/crystal/inspections/${encodeURIComponent(inspection.id)}`))
            .catch((error) => toast.error(error instanceof Error ? error.message : "Inspection failed"));
        event.target.value = "";
    };

    return (
        <div className="flex gap-1">
            {row.version && (
                <label
                    className="inline-flex size-8 cursor-pointer items-center justify-center rounded-md text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
                    title="Inspect with this recipe"
                >
                    <input
                        type="file"
                        accept=".png,.jpg,.jpeg,.bmp,.webp"
                        className="hidden"
                        onChange={handleInspect}
                    />
                    <FileUp className="size-4" />
                </label>
            )}
            <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                    if (confirm(`Delete recipe "${row.recipe.name}"?`)) deleteMutation.mutate();
                }}
                disabled={deleteMutation.isPending}
                title="Delete recipe"
                className="text-destructive hover:text-destructive"
            >
                {deleteMutation.isPending ? <Loader2 className="size-4 animate-spin" /> : <Trash2 className="size-4" />}
            </Button>
        </div>
    );
}

export default function CrystalRecipesPage() {
    const [adding, setAdding] = useState(false);
    const { recipesQuery, versionsQuery, models, rows } = useRecipeRows();
    const presentation = crystalErrorPresentation(
        recipesQuery.error ?? versionsQuery.error,
        "Recipes didn't load",
        "Check your connection, then try again.",
    );

    return (
        <PageShell width="wide">
            <Stack gap="md">
                <div className="flex items-center justify-between">
                    <div>
                        <h1 className="text-xl font-semibold flex items-center gap-2">
                            <Workflow aria-hidden="true" className="size-5" />
                            Inspection recipes
                        </h1>
                        <p className="text-sm text-muted-foreground">
                            Create an immutable version, publish it, then activate it on a station.
                        </p>
                    </div>
                    <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setAdding(true)}
                        disabled={adding}
                    >
                        <Plus aria-hidden="true" className="size-4" />
                        New recipe
                    </Button>
                </div>
                <QueryBoundary
                    isLoading={recipesQuery.isLoading || versionsQuery.isLoading}
                    isError={Boolean(recipesQuery.error ?? versionsQuery.error)}
                    error={recipesQuery.error ?? versionsQuery.error}
                    errorTitle={presentation.title}
                    errorDescription={presentation.description}
                    onRetry={() => {
                        void recipesQuery.refetch();
                        void versionsQuery.refetch();
                    }}
                >
                    <Card>
                        <CardContent className="p-0">
                            <div className="overflow-x-auto">
                                <table className="w-full text-sm">
                                    <thead>
                                        <tr className="border-b bg-muted/50 text-left">
                                            <th className="p-3 font-medium">Name</th>
                                            <th className="p-3 font-medium">Description</th>
                                            <th className="p-3 font-medium">Version</th>
                                            <th className="p-3 font-medium">Approved model</th>
                                            <th className="p-3 font-medium">Max defects</th>
                                            <th className="p-3 font-medium w-24">Actions</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {adding && (
                                            <NewRecipeRow
                                                onSave={() => setAdding(false)}
                                                onCancel={() => setAdding(false)}
                                            />
                                        )}
                                        {rows.map((row) => (
                                            <tr key={row.recipe.id} className="border-b hover:bg-muted/30">
                                                <td className="p-3 font-medium">{row.recipe.name}</td>
                                                <td className="p-3 text-muted-foreground">
                                                    {row.recipe.description ?? "—"}
                                                </td>
                                                <td className="p-3">
                                                    {row.version ? (
                                                        <span className="inline-flex items-center rounded-full bg-secondary px-2 py-0.5 text-xs">
                                                            {row.version.version}
                                                        </span>
                                                    ) : (
                                                        <span className="text-muted-foreground">—</span>
                                                    )}
                                                </td>
                                                <td className="p-3 text-muted-foreground">{row.modelName}</td>
                                                <td className="p-3">
                                                    {row.maxDefects !== null ? (
                                                        <span>{row.maxDefects}</span>
                                                    ) : (
                                                        <span className="text-muted-foreground">—</span>
                                                    )}
                                                </td>
                                                <td className="p-3">
                                                    <RecipeRowActions row={row} />
                                                </td>
                                            </tr>
                                        ))}
                                        {rows.length === 0 && !adding && (
                                            <tr>
                                                <td colSpan={6} className="p-8 text-center text-muted-foreground">
                                                    No recipes yet. Click "New recipe" to create one.
                                                </td>
                                            </tr>
                                        )}
                                    </tbody>
                                </table>
                            </div>
                        </CardContent>
                    </Card>
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
