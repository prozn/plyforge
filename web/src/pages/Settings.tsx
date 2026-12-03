import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  getGetInstanceDefaultsQueryKey,
  getPreviewTestMutationKey,
  setInstanceDefaults,
  useGetInstanceDefaults,
} from "@/api/generated";
import type { TestType } from "@/api/generated/model";
import { fromLayer, layerRows, toLayer } from "./defaultsLayers";
import { PageHeader } from "./Field";
import { LayerEditor, TEST_TYPE_OPTIONS, TypeToggle } from "./LayerEditor";
import type { Overrides } from "./newTestForm";

/**
 * Instance-wide settings, for admins: for now the instance's test defaults for each
 * test type, the bottom of every test's defaults stack.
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
        <TypeToggle value={type} options={TEST_TYPE_OPTIONS} onChange={setType} />
        <InstanceDefaultsEditor key={type} type={type} />
      </section>
    </div>
  );
}

function InstanceDefaultsEditor({ type }: { type: TestType }) {
  const queryClient = useQueryClient();
  const defaults = useGetInstanceDefaults(type);
  const mutation = useMutation({
    mutationFn: (values: Overrides) => setInstanceDefaults(type, toLayer("instance", values)),
    onSuccess: async (saved) => {
      queryClient.setQueryData(getGetInstanceDefaultsQueryKey(type), saved);
      // The next preview resolves against them.
      await queryClient.invalidateQueries({ queryKey: getPreviewTestMutationKey() });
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
      editable
      onSave={(values) => mutation.mutate(values)}
      saving={mutation.isPending}
      error={mutation.error}
    />
  );
}
