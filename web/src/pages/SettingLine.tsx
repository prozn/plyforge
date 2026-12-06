import { type KeyboardEvent, type ReactNode, useState } from "react";
import type { Book, JsonValue, Network, TestPreview } from "@/api/generated/model";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import {
  asParameters,
  defaultLayer,
  type Editor,
  effectiveValue,
  fileNames,
  formatParameters,
  formatValue,
  type Overrides,
  type OverrideValue,
  parseEdit,
  parseParameters,
  type SettingRow,
  sameValue,
  sourceTag,
  stackTitle,
  stackWith,
} from "./newTestForm";

// The Book and Network pickers' value for none: never a hash.
const NO_FILE = "none";
// A switch's values, as its choices.
const SWITCH_CHOICES = [
  { value: "on", label: "On" },
  { value: "off", label: "Off" },
];

const TAG_TONES = {
  instance: "bg-muted text-muted-foreground ring-border",
  engine: "bg-sky-500/10 text-sky-700 ring-sky-500/30 dark:text-sky-300",
  preset: "bg-violet-500/10 text-violet-700 ring-violet-500/30 dark:text-violet-300",
  override: "bg-amber-500/10 text-amber-700 ring-amber-500/40 dark:text-amber-300",
  edited: "bg-amber-500/10 text-amber-700 ring-amber-500/40 dark:text-amber-300",
};

export function Messages({ errors, warning }: { errors: string[] | undefined; warning?: boolean }) {
  if (!errors || errors.length === 0) return null;
  return (
    <div
      role={warning ? "status" : "alert"}
      className={cn("grid gap-0.5 text-xs", warning ? "text-amber-600" : "text-destructive")}
    >
      {errors.map((message) => (
        <p key={message}>{message}</p>
      ))}
    </div>
  );
}

/** A setting's name, underlined with its `help` on hover where it has some. */
export function SettingLabel({ label, help }: { label: string; help?: string | undefined }) {
  return (
    <span
      title={help}
      className={cn(
        "text-muted-foreground truncate",
        help && "cursor-help underline decoration-dotted underline-offset-2",
      )}
    >
      {label}
    </span>
  );
}

/**
 * The tag beside a setting naming the layer its value comes from, coloured by the
 * layer's kind, with more on hover.
 */
export function SourceTag({
  source,
  title,
  children,
}: {
  source: keyof typeof TAG_TONES;
  title?: string;
  children: ReactNode;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex max-w-40 shrink-0 items-center rounded px-1.5 py-px font-sans text-[11px] font-medium ring-1",
        TAG_TONES[source],
      )}
      data-testid="source-tag"
    >
      {/* A long Engine or Preset name stops short rather than widening the page. */}
      <span className="truncate">{children}</span>
    </span>
  );
}

/**
 * One setting: its effective value and the layer it comes from, with the whole stack on
 * hover. Clicking the value edits it in place; an edit that finishes becomes an
 * Override, even one equal to the default.
 */
export function SettingLine({
  row,
  editor,
  label,
  preview,
  overrides,
  profiles,
  books,
  networks,
  editing,
  errors,
  notices,
  changed,
  onEdit,
  onDone,
  onReset,
}: {
  row: SettingRow;
  editor: Editor;
  label: string;
  preview: TestPreview | undefined;
  overrides: Overrides;
  profiles: string[];
  books: readonly Book[];
  // The Networks of the side's Engine, for a side's Network.
  networks: readonly Network[];
  editing: boolean;
  errors: string[];
  notices: string[];
  // In a clone, the original's value where the setting now differs from it.
  changed?: { was: JsonValue | null; test: number };
  onEdit: () => void;
  onDone: (value: OverrideValue | undefined) => void;
  onReset: () => void;
}) {
  const overridden = row.path in overrides;
  const layers = stackWith(preview, row.path, overrides);
  const below = defaultLayer(layers);
  const value = overridden ? overrides[row.path] : below?.value;
  const tag = sourceTag(layers, overridden);
  const names = fileNames(books);
  const networkNames = fileNames(networks);
  const format = (shownValue: JsonValue | OverrideValue | null | undefined) =>
    formatValue(row.path, shownValue, names, networkNames);
  const shown =
    preview === undefined && !overridden
      ? "…"
      : format(effectiveValue(layers, row.path, overrides));
  const sameAsDefault = overridden && below !== undefined && sameValue(below.value, value);
  return (
    <div
      className={cn(
        "group grid gap-1 px-3 py-1 font-mono text-[13px]",
        overridden ? "bg-amber-500/5" : "hover:bg-muted/50",
      )}
      data-testid={`setting-${row.path}`}
    >
      <div className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)_auto] items-center gap-3 sm:grid-cols-[11rem_minmax(0,1fr)_auto]">
        <SettingLabel label={label} help={row.help} />
        {editing ? (
          <SettingEditor
            editor={editor}
            label={label}
            initial={value}
            profiles={profiles}
            books={books}
            networks={networks}
            onDone={onDone}
          />
        ) : (
          <button
            type="button"
            onClick={onEdit}
            className="truncate text-left"
            aria-label={`${label}: ${shown}. Change`}
            title={editor.kind === "parameters" ? parametersTitle(value) : undefined}
          >
            <span className={overridden ? "text-amber-700 dark:text-amber-300" : undefined}>
              {shown}
            </span>
            {overridden && below !== undefined && (
              <span className="text-muted-foreground ml-2">
                {sameAsDefault ? (
                  "(same as default)"
                ) : (
                  <span className="line-through">{format(below.value)}</span>
                )}
              </span>
            )}
            {changed && (
              <span
                className="ml-2 font-sans text-xs text-rose-600"
                title={`Test #${changed.test} had ${format(changed.was)}`}
                data-testid="clone-changed"
              >
                #{changed.test}: {format(changed.was)}
              </span>
            )}
            <span className="text-muted-foreground ml-2 text-xs opacity-0 group-hover:opacity-100">
              edit
            </span>
          </button>
        )}
        <span className="flex items-center gap-1">
          <SourceTag
            source={tag.source}
            title={
              layers.length > 0 ? stackTitle(row.path, layers, names, networkNames) : undefined
            }
          >
            {tag.text}
          </SourceTag>
          {overridden && (
            <button
              type="button"
              title="Back to the default"
              aria-label={`Reset ${label}`}
              onClick={onReset}
              className="text-muted-foreground text-xs hover:text-amber-600"
            >
              ↺
            </button>
          )}
        </span>
      </div>
      <div className="font-sans">
        <Messages errors={errors} />
        <Messages errors={notices} warning />
      </div>
    </div>
  );
}

/**
 * A setting's editor. Text and numbers finish on Enter or on leaving the field, if
 * anything was typed; Escape leaves the setting as it was. Picking a choice finishes at
 * once, even the default's own value, and so does an explicit none's button. A Book is
 * picked from the live ones, or none, and a side's Network from its Engine's live ones,
 * or none.
 */
export function SettingEditor({
  editor,
  label,
  initial,
  profiles,
  books,
  networks = [],
  onDone,
}: {
  editor: Editor;
  label: string;
  initial: unknown;
  profiles: string[];
  books: readonly Book[];
  networks?: readonly Network[];
  onDone: (value: OverrideValue | undefined) => void;
}) {
  if (editor.kind === "parameters") {
    return <ParametersEditor label={label} initial={initial} onDone={onDone} />;
  }
  return (
    <ValueEditor
      editor={editor}
      label={label}
      initial={initial}
      profiles={profiles}
      books={books}
      networks={networks}
      onDone={onDone}
    />
  );
}

/** The choices of a picked setting: none, then each live file by name. */
function fileChoices(none: string, files: readonly (Book | Network)[]) {
  return [
    { value: NO_FILE, label: none },
    ...files
      .filter((file) => file.state === "live")
      .map((file) => ({ value: file.sha256, label: file.name })),
  ];
}

function ValueEditor({
  editor,
  label,
  initial,
  profiles,
  books,
  networks,
  onDone,
}: {
  editor: Exclude<Editor, { kind: "parameters" }>;
  label: string;
  initial: unknown;
  profiles: string[];
  books: readonly Book[];
  networks: readonly Network[];
  onDone: (value: OverrideValue | undefined) => void;
}) {
  const start = typeof initial === "string" || typeof initial === "number" ? String(initial) : "";
  const [text, setText] = useState(start);
  const [touched, setTouched] = useState(false);
  const finish = () => onDone(touched ? parseEdit(editor, text) : undefined);
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      event.preventDefault();
      finish();
    } else if (event.key === "Escape") {
      event.preventDefault();
      onDone(undefined);
    }
  };
  if (
    editor.kind === "choice" ||
    editor.kind === "switch" ||
    editor.kind === "profile" ||
    editor.kind === "book" ||
    editor.kind === "network"
  ) {
    const picksFile = editor.kind === "book" || editor.kind === "network";
    const choices =
      editor.kind === "choice"
        ? editor.choices
        : editor.kind === "switch"
          ? SWITCH_CHOICES
          : editor.kind === "profile"
            ? profiles.map((name) => ({ value: name, label: name }))
            : editor.kind === "book"
              ? fileChoices("No Book", books)
              : fileChoices("No Network", networks);
    return (
      <NativeSelect
        aria-label={label}
        autoFocus
        value=""
        onChange={(event) => {
          const value = event.target.value;
          if (editor.kind === "switch") onDone(value === "on");
          else onDone(picksFile && value === NO_FILE ? null : value);
        }}
        onBlur={() => onDone(undefined)}
        className="h-7 font-mono text-[13px]"
      >
        <option value="" disabled>
          Choose…
        </option>
        {choices.map((choice) => (
          <option key={choice.value} value={choice.value}>
            {choice.label}
          </option>
        ))}
      </NativeSelect>
    );
  }
  return (
    <fieldset
      className="m-0 flex min-w-0 items-center gap-2 border-0 p-0"
      // The edit ends when focus leaves the editor, not when it moves to the none button.
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) finish();
      }}
    >
      <Input
        aria-label={label}
        autoFocus
        type={editor.kind === "text" ? "text" : "number"}
        step="any"
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          setTouched(true);
        }}
        onKeyDown={onKeyDown}
        className="h-7 font-mono text-[13px]"
      />
      {editor.kind === "nullable" && (
        <button
          type="button"
          // Keeps the field focused where a click doesn't focus a button (Safari), so the
          // edit doesn't end before the click.
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => onDone(null)}
          className="text-muted-foreground shrink-0 font-sans text-xs whitespace-nowrap hover:text-amber-600"
        >
          {editor.none}
        </button>
      )}
    </fieldset>
  );
}

function parametersTitle(value: unknown): string | undefined {
  const parameters = asParameters(value);
  return parameters && formatParameters(parameters);
}

/**
 * An SPSA test's parameters, one per line, as OpenBench takes them. The edit finishes
 * on leaving the field or on Ctrl+Enter, if anything was typed and every line reads;
 * otherwise it says which line it can't read and stays open. Escape leaves the setting
 * as it was.
 */
function ParametersEditor({
  label,
  initial,
  onDone,
}: {
  label: string;
  initial: unknown;
  onDone: (value: OverrideValue | undefined) => void;
}) {
  const [text, setText] = useState(() => formatParameters(asParameters(initial) ?? []));
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const finish = () => {
    if (!touched) return onDone(undefined);
    const parsed = parseParameters(text);
    if ("error" in parsed) setError(parsed.error);
    else onDone(parsed.parameters);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      finish();
    } else if (event.key === "Escape") {
      event.preventDefault();
      onDone(undefined);
    }
  };
  return (
    <div className="grid min-w-0 gap-1">
      <textarea
        aria-label={label}
        // biome-ignore lint/a11y/noAutofocus: the field opens because it was clicked to edit
        autoFocus
        rows={Math.max(3, text.split("\n").length + 1)}
        spellCheck={false}
        placeholder="Futility, int, 100, 0, 200, 10, 0.002"
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          setTouched(true);
          setError(null);
        }}
        onKeyDown={onKeyDown}
        onBlur={finish}
        className="border-input bg-background focus-visible:ring-ring/50 w-full rounded-md border px-2 py-1 font-mono text-[13px] outline-none focus-visible:ring-[3px]"
      />
      <p className="text-muted-foreground font-sans text-xs">
        One per line: name, int or float, start, min, max, c_end, r_end. Ctrl+Enter to finish.
      </p>
      {error && <Messages errors={[error]} />}
    </div>
  );
}
