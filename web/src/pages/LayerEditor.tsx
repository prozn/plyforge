import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiProblem } from "@/api/fetcher";
import { getPreviewTestMutationKey } from "@/api/generated";
import type { Source, TestType } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { type Inherited, type LayerKind, type LayerRow, layerFieldOf } from "./defaultsLayers";
import { formatValue, type Overrides, type SettingPath } from "./newTestForm";
import { Messages, SettingEditor, TAG_TONES } from "./SettingLine";

/** A save's problems beside the settings they name, and the rest apart. */
function layerErrors(
  kind: LayerKind,
  error: Error | null,
): { fields: Record<string, string[]>; rest: string[] } {
  const fields: Record<string, string[]> = {};
  const rest: string[] = [];
  if (error === null) return { fields, rest };
  if (!(error instanceof ApiProblem) || error.errors.length === 0) {
    return { fields, rest: [error.message] };
  }
  for (const issue of error.errors) {
    const field = layerFieldOf(kind, issue.loc);
    if (field === undefined) rest.push(issue.msg);
    else fields[field] = [...(fields[field] ?? []), issue.msg];
  }
  return { fields, rest };
}

/**
 * One layer of the defaults stack as a monospace settings list: each setting's value
 * in this layer, tagged with the layer's name, or the value it passes through from
 * below, tagged with where that comes from. Clicking a value edits it in place; ↺
 * clears it, so the layer below passes through again, where the layer may leave a
 * setting out. Edits wait for Save.
 */
export function LayerEditor({
  kind,
  rows,
  saved,
  own,
  inherited,
  profiles,
  editable,
  onSave,
  saving,
  error,
}: {
  kind: LayerKind;
  rows: LayerRow[];
  saved: Overrides;
  // This layer's source and name, for the tags of its own values.
  own: { source: Source; label: string };
  inherited: (path: SettingPath) => Inherited | undefined;
  profiles: string[];
  editable: boolean;
  onSave: (values: Overrides) => void;
  saving: boolean;
  error: Error | null;
}) {
  const [values, setValues] = useState<Overrides>(saved);
  const [editing, setEditing] = useState<SettingPath | null>(null);
  const dirty = JSON.stringify(values) !== JSON.stringify(saved);
  // The instance's defaults give every setting of their type.
  const clearable = kind !== "instance";
  const problems = layerErrors(kind, error);
  return (
    <div className="grid gap-2">
      <div className="rounded-lg border py-1" data-testid={`layer-${kind}`}>
        {rows.map((row) => {
          const given = row.path in values;
          const below = inherited(row.path);
          const value = given ? values[row.path] : below?.value;
          const tag = given ? own : below;
          const shown = value === undefined ? "–" : formatValue(row.path, value);
          return (
            <div
              key={row.path}
              className="group grid gap-1 px-3 py-1 font-mono text-[13px]"
              data-testid={`layer-setting-${row.path}`}
            >
              <div className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)_auto] items-center gap-3 sm:grid-cols-[11rem_minmax(0,1fr)_auto]">
                <span className="text-muted-foreground truncate">{row.label}</span>
                {editing === row.path ? (
                  <SettingEditor
                    editor={row.editor}
                    label={row.label}
                    initial={value}
                    profiles={profiles}
                    onDone={(edited) => {
                      if (edited !== undefined) setValues({ ...values, [row.path]: edited });
                      setEditing(null);
                    }}
                  />
                ) : editable ? (
                  <button
                    type="button"
                    onClick={() => setEditing(row.path)}
                    className={cn("truncate text-left", !given && "text-muted-foreground")}
                    aria-label={`${row.label}: ${shown}. Change`}
                  >
                    {shown}
                    <span className="text-muted-foreground ml-2 text-xs opacity-0 group-hover:opacity-100">
                      edit
                    </span>
                  </button>
                ) : (
                  <span className={cn("truncate", !given && "text-muted-foreground")}>{shown}</span>
                )}
                <span className="flex items-center gap-1">
                  {tag && (
                    <span
                      title={
                        given && below
                          ? `${below.label}: ${formatValue(row.path, below.value)}\n${own.label}: ${shown}`
                          : undefined
                      }
                      className={cn(
                        "inline-flex shrink-0 items-center rounded px-1.5 py-px font-sans text-[11px] font-medium ring-1",
                        TAG_TONES[tag.source],
                      )}
                      data-testid="source-tag"
                    >
                      {tag.label}
                    </span>
                  )}
                  {editable && clearable && given && (
                    <button
                      type="button"
                      title={below ? `Inherit ${below.label}'s value` : "Clear"}
                      aria-label={`Clear ${row.label}`}
                      onClick={() => {
                        const { [row.path]: _, ...rest } = values;
                        setValues(rest);
                      }}
                      className="text-muted-foreground text-xs hover:text-amber-600"
                    >
                      ↺
                    </button>
                  )}
                </span>
              </div>
              <div className="font-sans">
                <Messages errors={problems.fields[row.path]} />
              </div>
            </div>
          );
        })}
      </div>
      <Messages
        errors={[
          ...problems.rest,
          ...Object.entries(problems.fields)
            .filter(([field]) => !rows.some((row) => row.path === field))
            .flatMap(([field, messages]) => messages.map((m) => `${field}: ${m}`)),
        ]}
      />
      {editable && dirty && (
        <div className="flex gap-2">
          <Button size="sm" disabled={saving} onClick={() => onSave(values)}>
            Save
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={saving}
            onClick={() => {
              setValues(saved);
              setEditing(null);
            }}
          >
            Discard
          </Button>
        </div>
      )}
    </div>
  );
}

/** A choice between the two test types, as the defaults of each are their own. */
export function TypeToggle<T extends string>({
  value,
  options,
  onChange,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}) {
  return (
    <div className="bg-muted inline-flex w-fit rounded-lg p-0.5">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
          className={cn(
            "rounded-md px-3 py-1 text-sm",
            value === option.value
              ? "bg-background shadow-xs"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export const TEST_TYPE_OPTIONS: { value: TestType; label: string }[] = [
  { value: "fixed_games", label: "Fixed-games" },
  { value: "sprt", label: "SPRT" },
];

/** A saved layer changes what the next New test preview resolves. */
export function usePreviewRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: getPreviewTestMutationKey() });
}
