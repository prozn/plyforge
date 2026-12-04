import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  getGetInstanceDefaultsQueryKey,
  getGetInstanceSettingsQueryKey,
  setInstanceDefaults,
  updateInstanceSettings,
  useGetInstanceDefaults,
  useGetInstanceSettings,
} from "@/api/generated";
import type { InstanceSettingsUpdate, TestType } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { FormError } from "./AuthCard";
import { fromLayer, layerRows, toLayer } from "./defaultsLayers";
import { Field, PageHeader } from "./Field";
import { LayerEditor, usePreviewRefresh } from "./LayerEditor";
import type { Overrides } from "./newTestForm";
import { TestTypeToggle } from "./TestTypeToggle";
import { useBooks } from "./useBooks";

/**
 * Instance-wide settings, for admins: the instance's test defaults for each test type,
 * the bottom of every test's defaults stack, and how long PGNs are kept.
 */
export function Settings() {
  const [type, setType] = useState<TestType>("sprt");
  return (
    <div className="grid max-w-3xl gap-4">
      <PageHeader title="Settings" />
      <section className="grid gap-3">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h2 className="font-medium">Test defaults</h2>
          <p className="text-muted-foreground text-sm">
            Every test starts from these, unless its Engine, Preset or author gives another value.
            Tests already created keep theirs.
          </p>
        </div>
        <TestTypeToggle value={type} onChange={setType} />
        <InstanceDefaultsEditor key={type} type={type} />
      </section>
      <PgnRetention />
    </div>
  );
}

/** A retention limit as typed: a whole number, or null for none when left blank. */
function limitOf(text: FormDataEntryValue | null): number | null {
  const trimmed = String(text ?? "").trim();
  return trimmed === "" ? null : Number(trimmed);
}

/** The two PGN retention rules, each off when left blank. */
function PgnRetention() {
  const queryClient = useQueryClient();
  const settings = useGetInstanceSettings().data;
  const mutation = useMutation({
    mutationFn: (body: InstanceSettingsUpdate) => updateInstanceSettings(body),
    onSuccess: (updated) => queryClient.setQueryData(getGetInstanceSettingsQueryKey(), updated),
  });
  if (!settings) return null;

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate({
      pgn_retention_days: limitOf(form.get("pgn_retention_days")),
      pgn_max_mb: limitOf(form.get("pgn_max_mb")),
    });
  }

  return (
    <section className="grid gap-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-medium">PGN retention</h2>
        <p className="text-muted-foreground text-sm">
          Tests that save PGNs keep them until these delete them, finished tests' only, oldest
          first. Leave one blank to keep PGNs regardless.
        </p>
      </div>
      <form onSubmit={save} className="grid max-w-sm gap-3">
        <Field label="Delete PGNs this many days after a test finishes">
          {(id) => (
            <Input
              id={id}
              name="pgn_retention_days"
              type="number"
              min={1}
              defaultValue={settings.pgn_retention_days ?? ""}
            />
          )}
        </Field>
        <Field label="Keep all PGNs within this many MB">
          {(id) => (
            <Input
              id={id}
              name="pgn_max_mb"
              type="number"
              min={1}
              defaultValue={settings.pgn_max_mb ?? ""}
            />
          )}
        </Field>
        <Button type="submit" variant="outline" disabled={mutation.isPending}>
          Save retention
        </Button>
        <FormError error={mutation.error} />
      </form>
    </section>
  );
}

function InstanceDefaultsEditor({ type }: { type: TestType }) {
  const queryClient = useQueryClient();
  const refresh = usePreviewRefresh();
  const defaults = useGetInstanceDefaults(type);
  const books = useBooks();
  const mutation = useMutation({
    mutationFn: (values: Overrides) => setInstanceDefaults(type, toLayer("instance", values)),
    onSuccess: async (saved) => {
      queryClient.setQueryData(getGetInstanceDefaultsQueryKey(type), saved);
      await refresh();
    },
  });
  if (!defaults.data) return null;
  const saved = fromLayer("instance", defaults.data);
  return (
    <LayerEditor
      key={JSON.stringify(saved)}
      kind="instance"
      rows={layerRows("instance", type)}
      saved={saved}
      own={{ source: "instance", label: "Instance" }}
      inherited={() => undefined}
      profiles={[]}
      books={books}
      editable
      onSave={(values) => mutation.mutate(values)}
      saving={mutation.isPending}
      error={mutation.error}
    />
  );
}
