import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  getGetInstanceDefaultsQueryKey,
  setInstanceDefaults,
  useGetInstanceDefaults,
} from "@/api/generated";
import type { TestType } from "@/api/generated/model";
import { fromLayer, layerRows, toLayer } from "./defaultsLayers";
import { PageHeader } from "./Field";
import { type LayerAccess, LayerEditor, usePreviewRefresh } from "./LayerEditor";
import type { Overrides } from "./newTestForm";
import { TestTypeToggle } from "./TestTypeToggle";
import { useBooks } from "./useBooks";

// Only admins reach the instance's defaults, and they may change every setting.
const ADMIN: LayerAccess = { editable: true, locked: new Set() };

/** The instance's test defaults for each test type, for admins: the bottom of every test's
 * defaults stack. */
export function TestDefaults() {
  const [type, setType] = useState<TestType>("sprt");
  return (
    <div className="grid max-w-3xl gap-4">
      <PageHeader title="Test defaults" />
      <p className="text-muted-foreground text-sm">
        Every test starts from these, unless its Engine, Preset or author gives another value. Tests
        already created keep theirs.
      </p>
      <TestTypeToggle value={type} onChange={setType} />
      <InstanceDefaultsEditor key={type} type={type} />
    </div>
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
      access={ADMIN}
      onSave={(values) => mutation.mutate(values)}
      saving={mutation.isPending}
      error={mutation.error}
    />
  );
}
