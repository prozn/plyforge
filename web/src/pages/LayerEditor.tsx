import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiProblem } from "@/api/fetcher";
import { getPreviewTestMutationKey } from "@/api/generated";
import type { Book, Network, Source } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { type Inherited, type LayerKind, type LayerRow, layerFieldOf } from "./defaultsLayers";
import {
  type FormSettingPath,
  fileNames,
  formatValue,
  matchesShownPath,
  type Overrides,
  settingErrors,
} from "./newTestForm";
import { Messages, SettingEditor, SettingLabel, SourceTag } from "./SettingLine";

/**
 * What the viewer may change of a layer: nothing unless it's `editable`, and never its
 * `locked` settings, such as a member's priority and throughput.
 */
export interface LayerAccess {
  editable: boolean;
  locked: ReadonlySet<string>;
}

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
 * setting out. Edits wait for Save. Locked settings show but don't change.
 */
export function LayerEditor({
  kind,
  rows,
  saved,
  own,
  inherited,
  profiles,
  books,
  networks = [],
  access,
  onSave,
  saving,
  error,
  flush = false,
}: {
  kind: LayerKind;
  rows: LayerRow[];
  saved: Overrides;
  // This layer's source and name, for the tags of its own values.
  own: { source: Source; label: string };
  inherited: (path: FormSettingPath) => Inherited | undefined;
  profiles: string[];
  books: readonly Book[];
  // A Preset's Engine's Networks, for the Network it may name.
  networks?: readonly Network[];
  access: LayerAccess;
  onSave: (values: Overrides) => void;
  saving: boolean;
  error: Error | null;
  // Rows straight in the surrounding panel's body rather than in a box of their own.
  flush?: boolean;
}) {
  const [values, setValues] = useState<Overrides>(saved);
  const [editing, setEditing] = useState<FormSettingPath | null>(null);
  const dirty = JSON.stringify(values) !== JSON.stringify(saved);
  // The instance's defaults give every setting of their type.
  const clearable = kind !== "instance";
  const problems = layerErrors(kind, error);
  const names = fileNames(books);
  const networkNames = fileNames(networks);
  const format = (path: FormSettingPath, value: Overrides[FormSettingPath]) =>
    formatValue(path, value, names, networkNames);
  const shownPaths = new Set<string>(rows.map((row) => row.path));
  return (
    <div className={cn("grid gap-2", flush && "pb-3 [&>:not(:first-child)]:mx-3")}>
      <div
        className={cn("py-1", !flush && "bg-card rounded-lg border")}
        data-testid={`layer-${kind}`}
      >
        {rows.map((row) => {
          const given = row.path in values;
          const below = inherited(row.path);
          const value = given ? values[row.path] : below?.value;
          const tag = given ? own : below;
          const shown = value === undefined ? "–" : format(row.path, value);
          const rowErrors = settingErrors(problems.fields, row.path);
          const isEditing = editing === row.path;
          const changeable = access.editable && !access.locked.has(row.path);
          return (
            <div
              key={row.path}
              className="group grid gap-1 px-3 py-1 font-mono text-[13px]"
              data-testid={`layer-setting-${row.path}`}
            >
              <div className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)_auto] items-center gap-3 sm:grid-cols-[11rem_minmax(0,1fr)_auto]">
                <SettingLabel label={row.label} help={row.help} />
                {isEditing ? (
                  <SettingEditor
                    editor={row.editor}
                    label={row.label}
                    initial={value}
                    profiles={profiles}
                    books={books}
                    networks={networks}
                    subfieldErrors={rowErrors.subfields}
                    onDone={(edited) => {
                      if (edited !== undefined) setValues({ ...values, [row.path]: edited });
                      setEditing(null);
                    }}
                  />
                ) : changeable ? (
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
                    <SourceTag
                      source={tag.source}
                      title={
                        given && below
                          ? `${below.label}: ${format(row.path, below.value)}\n${own.label}: ${shown}`
                          : undefined
                      }
                    >
                      {tag.label}
                    </SourceTag>
                  )}
                  {changeable && clearable && given && (
                    <button
                      type="button"
                      title={below ? `Inherit ${below.label}'s value` : "Clear"}
                      aria-label={`Clear ${row.label}`}
                      onClick={() => {
                        const { [row.path]: _, ...rest } = values;
                        setValues(rest);
                      }}
                      className="text-muted-foreground text-xs hover:text-warning"
                    >
                      ↺
                    </button>
                  )}
                </span>
              </div>
              <div className="font-sans">
                <Messages errors={isEditing ? rowErrors.row : rowErrors.all} />
              </div>
            </div>
          );
        })}
      </div>
      <Messages
        errors={[
          ...problems.rest,
          ...Object.entries(problems.fields)
            .filter(([field]) => !matchesShownPath(field, shownPaths))
            .flatMap(([field, messages]) => messages.map((m) => `${field}: ${m}`)),
        ]}
      />
      {access.editable && dirty && (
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

/** A saved layer changes what the next New test preview resolves. */
export function usePreviewRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: getPreviewTestMutationKey() });
}
