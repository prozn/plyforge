import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  createPreset,
  deletePreset,
  getGetEngineDefaultsViewQueryKey,
  getGetEngineQueryKey,
  getListEnginesQueryKey,
  setEngineDefaults,
  updatePreset,
  useGetEngineDefaultsView,
} from "@/api/generated";
import type {
  Engine,
  EngineDefaultsView,
  Preset,
  PresetUpdate,
  TestType,
} from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CountedTitle, Panel } from "@/components/ui/panel";
import { count } from "@/lib/format";
import { FormError } from "./AuthCard";
import { engineInherited, fromLayer, layerRows, toLayer } from "./defaultsLayers";
import { type LayerAccess, LayerEditor, usePreviewRefresh } from "./LayerEditor";
import type { Overrides } from "./newTestForm";
import { TestTypeToggle } from "./TestTypeToggle";
import { useBooks } from "./useBooks";
import { useNetworks } from "./useNetworks";

function defaultProfile(engine: Engine): string {
  return engine.build_profiles.find((profile) => profile.is_default)?.name ?? "";
}

function profileNames(engine: Engine): string[] {
  return engine.build_profiles.map((profile) => profile.name);
}

/**
 * The Engine's Test defaults panel, for each test type, over the instance's: test-wide
 * values apply to tests with it on Dev, and each side's to the side it plays. The rows
 * run to the panel's edges, as on the New test form.
 */
export function EngineDefaults({ engine, access }: { engine: Engine; access: LayerAccess }) {
  const [type, setType] = useState<TestType>("sprt");
  return (
    <Panel title="Test defaults" flush>
      <div className="grid gap-3 border-b p-3">
        <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">
          Test-wide settings apply when {engine.name} plays Dev; Dev and Base settings apply to the
          side it plays. A setting it leaves out takes the instance's.
        </p>
        <TestTypeToggle value={type} onChange={setType} />
      </div>
      <EngineDefaultsEditor key={type} engine={engine} type={type} access={access} />
    </Panel>
  );
}

function EngineDefaultsEditor({
  engine,
  type,
  access,
}: {
  engine: Engine;
  type: TestType;
  access: LayerAccess;
}) {
  const queryClient = useQueryClient();
  const refresh = usePreviewRefresh();
  const defaults = useGetEngineDefaultsView(engine.slug, type);
  const books = useBooks();
  const mutation = useMutation({
    mutationFn: (values: Overrides) =>
      setEngineDefaults(engine.slug, type, toLayer("engine", values)),
    onSuccess: async (saved) => {
      queryClient.setQueryData<EngineDefaultsView>(
        getGetEngineDefaultsViewQueryKey(engine.slug, type),
        (view) => view && { ...view, settings: saved },
      );
      await refresh();
    },
  });
  if (!defaults.data) return null;
  const { settings, inherited } = defaults.data;
  const rows = layerRows("engine", type);
  // Only the settings the type has: an SPSA test's one configuration takes Dev's, so
  // Base values saved before then go with the next save.
  const saved = Object.fromEntries(
    Object.entries(fromLayer("engine", settings)).filter(([path]) =>
      rows.some((row) => row.path === path),
    ),
  );
  const profile = defaultProfile(engine);
  return (
    <LayerEditor
      key={JSON.stringify(saved)}
      kind="engine"
      rows={rows}
      saved={saved}
      own={{ source: "engine", label: engine.name }}
      inherited={(path) => engineInherited(path, inherited, profile)}
      profiles={profileNames(engine)}
      books={books}
      access={access}
      onSave={(values) => mutation.mutate(values)}
      saving={mutation.isPending}
      error={mutation.error}
      flush
    />
  );
}

/**
 * Shows an Engine as a save returned it, on its page, in the Engine list the test form
 * picks from, and in the next preview.
 */
export function useEngineSaved() {
  const queryClient = useQueryClient();
  const refresh = usePreviewRefresh();
  return async (updated: Engine) => {
    queryClient.setQueryData(getGetEngineQueryKey(updated.slug), updated);
    await queryClient.invalidateQueries({ queryKey: getListEnginesQueryKey() });
    await refresh();
  };
}

function usePresetMutation<T>(call: (value: T) => Promise<Engine>) {
  return useMutation({ mutationFn: call, onSuccess: useEngineSaved() });
}

/**
 * The Engine's Presets panel: named sets of settings, which tests with it on Dev may apply
 * over its defaults. A Preset applies to either test type, and its per-side values to both
 * sides. Each is a row that opens onto its settings.
 */
export function Presets({ engine, access }: { engine: Engine; access: LayerAccess }) {
  const [name, setName] = useState("");
  const create = usePresetMutation((presetName: string) =>
    createPreset(engine.slug, { name: presetName, settings: {} }),
  );

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate(name.trim(), { onSuccess: () => setName("") });
  }

  return (
    <Panel title={<CountedTitle label="Presets" count={count(engine.presets.length)} />} flush>
      <div className="grid divide-y">
        {engine.presets.length === 0 && (
          <p className="text-muted-foreground p-3 text-sm [overflow-wrap:anywhere]">
            {engine.name} has no Presets.
          </p>
        )}
        {engine.presets.map((preset) => (
          <PresetItem key={preset.name} engine={engine} preset={preset} access={access} />
        ))}
        {access.editable && (
          <form onSubmit={submit} className="grid gap-2 p-3">
            <div className="flex gap-2">
              <Input
                aria-label="New Preset's name"
                placeholder="LTC"
                value={name}
                onChange={(event) => setName(event.target.value)}
                className="max-w-xs"
              />
              <Button type="submit" variant="outline" disabled={create.isPending || !name.trim()}>
                Add Preset
              </Button>
            </div>
            <FormError error={create.error} />
          </form>
        )}
      </div>
    </Panel>
  );
}

function PresetItem({
  engine,
  preset,
  access,
}: {
  engine: Engine;
  preset: Preset;
  access: LayerAccess;
}) {
  const update = usePresetMutation((body: PresetUpdate) =>
    updatePreset(engine.slug, preset.name, body),
  );
  const remove = usePresetMutation(() => deletePreset(engine.slug, preset.name));
  const books = useBooks();
  const networks = useNetworks(engine.slug);
  const saved = fromLayer("preset", preset.settings);
  return (
    <details className="group" data-testid={`preset-${preset.name}`}>
      <summary className="flex cursor-pointer flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 select-none">
        <span className="font-medium">{preset.name}</span>
        <span className="text-muted-foreground text-xs">
          {Object.keys(saved).length} setting{Object.keys(saved).length === 1 ? "" : "s"}
        </span>
        {access.editable && (
          <span className="ml-auto space-x-3 text-xs">
            <button
              type="button"
              className="underline"
              onClick={() => {
                const renamed = window.prompt(`Rename the Preset ${preset.name} to`, preset.name);
                if (renamed?.trim() && renamed.trim() !== preset.name) {
                  update.mutate({ name: renamed.trim() });
                }
              }}
            >
              Rename
            </button>
            <button
              type="button"
              className="underline"
              onClick={() => {
                if (
                  window.confirm(`Delete the Preset ${preset.name}? Its tests keep their settings.`)
                ) {
                  remove.mutate(undefined);
                }
              }}
            >
              Delete
            </button>
          </span>
        )}
      </summary>
      <div className="grid gap-2 border-t">
        <div className="mx-3 mt-3 empty:hidden">
          <FormError error={remove.error ?? (update.variables?.name ? update.error : null)} />
        </div>
        <LayerEditor
          key={JSON.stringify(saved)}
          kind="preset"
          rows={layerRows("preset", "sprt")}
          saved={saved}
          own={{ source: "preset", label: preset.name }}
          inherited={() => undefined}
          profiles={profileNames(engine)}
          books={books}
          networks={networks}
          access={access}
          onSave={(values) => update.mutate({ settings: toLayer("preset", values) })}
          saving={update.isPending}
          error={update.variables?.settings ? update.error : null}
          flush
        />
      </div>
    </details>
  );
}
