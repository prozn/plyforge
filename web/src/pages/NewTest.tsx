import { keepPreviousData, skipToken, useMutation, useQuery } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, type KeyboardEvent, useEffect, useState } from "react";
import {
  createTest,
  getPreviewTestMutationKey,
  previewTest,
  useGetEligibility,
  useGetEngine,
  useListEngines,
  useResolveRevision,
} from "@/api/generated";
import type { Engine, TestDraft, TestPreview, TestType } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { benchNote } from "./benchLabels";
import { eligibilitySummary } from "./eligibilityLabels";
import { type LinkedEngine, startingEngine } from "./engineSettings";
import { Field, PageHeader } from "./Field";
import {
  defaultLayer,
  draftOverrides,
  type Editor,
  editorOf,
  fieldErrors,
  fieldOf,
  formatValue,
  grouped,
  labelOf,
  type Overrides,
  parseEdit,
  recall,
  remember,
  type SettingRow,
  type Side,
  sourceTag,
  splitRows,
  stackTitle,
  stackWith,
  withEngineChanged,
  withOverride,
  withoutOverride,
} from "./newTestForm";

const route = getRouteApi("/_app/tests/new");

const TYPES: { type: TestType; label: string }[] = [
  { type: "fixed_games", label: "Fixed-games" },
  { type: "sprt", label: "SPRT" },
];

// The form's fields apart from the settings, which a server message may name.
const SIDE_FIELDS = ["engine", "ref", "bench"];
const OTHER_FIELDS = ["preset", "title", "description"];

const TAG_TONES = {
  instance: "bg-muted text-muted-foreground ring-border",
  engine: "bg-sky-500/10 text-sky-700 ring-sky-500/30 dark:text-sky-300",
  preset: "bg-violet-500/10 text-violet-700 ring-violet-500/30 dark:text-violet-300",
  override: "bg-amber-500/10 text-amber-700 ring-amber-500/40 dark:text-amber-300",
  edited: "bg-amber-500/10 text-amber-700 ring-amber-500/40 dark:text-amber-300",
};

const textareaClass =
  "placeholder:text-muted-foreground dark:bg-input/30 border-input w-full min-w-0 rounded-md border bg-transparent px-3 py-2 text-base shadow-xs outline-none md:text-sm focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]";

/**
 * Creating a test: its type, each side's Engine, Revision and optional Bench, a Preset of
 * Dev's Engine, and a title and description. Every other setting comes from the
 * defaults stack, which the server resolves as the form changes; the author changes one
 * in place, as an Override.
 */
export function NewTest() {
  // Archived Engines take no new tests.
  const engines = useListEngines({ limit: 200, archived: false });
  const navigate = useNavigate();
  const search = route.useSearch();
  const [remembered] = useState(recall);
  const [type, setType] = useState<TestType>("fixed_games");
  // Dev's Engine as picked in the form; until then, the one the link names, if any.
  const [chosen, setChosen] = useState<string | null>(null);
  // Base's Engine as picked; until then, Dev's.
  const [baseChosen, setBaseChosen] = useState<string | null>(null);
  // Each Revision as last typed, once the field is left. Base's defaults to its
  // Engine's default Base ref.
  const [devRef, setDevRef] = useState("");
  const [baseRef, setBaseRef] = useState("");
  const [devBench, setDevBench] = useState("");
  const [baseBench, setBaseBench] = useState("");
  // Undefined until picked: the remembered one, if Dev's Engine still has it.
  const [presetChosen, setPresetChosen] = useState<string | null | undefined>(undefined);
  const [overrides, setOverrides] = useState<Overrides>({});
  const [editing, setEditing] = useState<{ path: string; wasChanged: boolean } | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");

  const items = engines.data?.items ?? [];
  // A linked Engine missing from the list may have been renamed or archived.
  const listed = items.some((e) => e.slug === search.engine);
  const linked = useGetEngine(search.engine ?? "", {
    query: {
      enabled: engines.data !== undefined && search.engine !== undefined && !listed,
      retry: false,
    },
  });
  const lookup: LinkedEngine = linked.data ?? (linked.isError ? "missing" : "loading");
  // The picker holds the first page of Engines, plus a linked one beyond it.
  const extra = linked.data && !linked.data.archived_at && !listed ? [linked.data] : [];
  const pickable = items.some((e) => e.slug === linked.data?.slug) ? items : [...extra, ...items];
  // Without a link, the form starts on the viewer's last Dev Engine, if it's still here.
  const recalled =
    search.engine === undefined && items.some((e) => e.slug === remembered?.engine)
      ? (remembered?.engine ?? null)
      : null;
  const { engine: devEngine, notice } = startingEngine(
    pickable,
    chosen ?? recalled,
    search.engine,
    lookup,
  );
  const baseEngine =
    (baseChosen === null ? undefined : pickable.find((e) => e.slug === baseChosen)) ?? devEngine;
  const presetNames = devEngine?.presets.map((p) => p.name) ?? [];
  const preset =
    presetChosen !== undefined
      ? presetChosen
      : remembered?.engine === devEngine?.slug && presetNames.includes(remembered?.preset ?? "")
        ? (remembered?.preset ?? null)
        : null;

  const draft: TestDraft | null =
    devEngine && baseEngine
      ? {
          type,
          dev: { engine: devEngine.slug, ref: devRef || null, bench: benchOf(devBench) },
          base: { engine: baseEngine.slug, ref: baseRef || null, bench: benchOf(baseBench) },
          preset,
          overrides: draftOverrides(overrides, type),
        }
      : null;
  const preview = useQuery({
    queryKey: [...getPreviewTestMutationKey(), draft],
    queryFn: draft ? () => previewTest(draft) : skipToken,
    placeholderData: keepPreviousData,
    retry: false,
  });
  // The last preview that resolved, shown while a later draft has problems.
  const [shown, setShown] = useState<TestPreview | undefined>(undefined);
  useEffect(() => {
    if (preview.data) setShown(preview.data);
  }, [preview.data]);

  const body: TestDraft | null = draft && { ...draft, title, description };
  const mutation = useMutation({
    mutationFn: (submitted: TestDraft) => createTest(submitted),
    onSuccess: async (test) => {
      await navigate({ to: "/tests/$testId", params: { testId: test.id } });
    },
  });
  // A failed create's problems stand until the draft changes; then the preview's do.
  const submittedNow =
    mutation.isError && JSON.stringify(mutation.variables) === JSON.stringify(body);
  const problems = fieldErrors(submittedNow ? mutation.error : preview.error);
  const notices = noticesByField(preview.data?.notices ?? []);

  function changeDevEngine(slug: string) {
    setChosen(slug);
    let next = withEngineChanged(overrides, "dev");
    // Base follows Dev until picked, so its Engine changes too.
    if (baseChosen === null) {
      next = withEngineChanged(next, "base");
      setBaseRef("");
    }
    setOverrides(next);
    // A Preset belongs to Dev's Engine.
    const engine = pickable.find((e) => e.slug === slug);
    const kept = engine?.presets.some((p) => p.name === preset) ? preset : null;
    setPresetChosen(kept);
    remember({ engine: slug, preset: kept });
  }

  function changeBaseEngine(slug: string) {
    setBaseChosen(slug);
    setBaseRef("");
    setOverrides(withEngineChanged(overrides, "base"));
  }

  function choosePreset(name: string | null) {
    setPresetChosen(name);
    if (devEngine) remember({ engine: devEngine.slug, preset: name });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (body) mutation.mutate(body);
  }

  if (engines.data && items.length === 0) {
    return (
      <>
        <PageHeader title="New test" />
        <p className="text-sm">
          Register an Engine first, on the{" "}
          <Link to="/engines" className="underline">
            Engines
          </Link>{" "}
          page.
        </p>
      </>
    );
  }

  // Still looking up the Engine the link names.
  if (engines.data && devEngine === undefined) return null;

  const { changed, defaults } = splitRows(type, overrides, editing);
  const shownPaths = new Set([
    ...changed.map((row) => row.path),
    ...defaults.map((row) => row.path),
    ...(["dev", "base"] as const).flatMap((side) => SIDE_FIELDS.map((f) => `${side}.${f}`)),
    ...OTHER_FIELDS,
  ]);
  // Messages naming a field the form doesn't show go with the others.
  const elsewhere = Object.entries(problems.fields)
    .filter(([field]) => !shownPaths.has(field))
    .flatMap(([field, messages]) => messages.map((m) => `${field}: ${m}`));
  const line = (row: SettingRow) => (
    <SettingLine
      key={row.path}
      row={row}
      editor={editorOf(row, type)}
      label={labelOf(row, type)}
      preview={shown}
      overrides={overrides}
      profiles={profilesFor(row.path, devEngine, baseEngine)}
      editing={editing?.path === row.path}
      errors={problems.fields[row.path] ?? []}
      notices={notices[row.path] ?? []}
      onEdit={() => setEditing({ path: row.path, wasChanged: row.path in overrides })}
      onDone={(value) => {
        if (value !== undefined) setOverrides(withOverride(overrides, row.path, value));
        setEditing(null);
      }}
      onReset={() => setOverrides(withoutOverride(overrides, row.path))}
    />
  );

  return (
    <>
      <PageHeader title="New test" />
      {notice && (
        <p className="mb-4 max-w-xl text-sm text-amber-600" role="status">
          {notice}
        </p>
      )}
      <form onSubmit={submit} className="grid items-start gap-6 lg:grid-cols-[22rem_1fr]">
        <div className="grid min-w-0 gap-4">
          <fieldset className="grid gap-2">
            <legend className="mb-2 text-sm font-medium">Test type</legend>
            <div className="bg-muted inline-flex w-fit rounded-lg p-0.5">
              {TYPES.map((option) => (
                <button
                  key={option.type}
                  type="button"
                  aria-pressed={type === option.type}
                  onClick={() => setType(option.type)}
                  className={cn(
                    "rounded-md px-3 py-1 text-sm",
                    type === option.type
                      ? "bg-background shadow-xs"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </fieldset>
          {devEngine && baseEngine && (
            <>
              <SideCard
                side="dev"
                engines={pickable}
                engine={devEngine}
                onEngine={changeDevEngine}
                gitRef={devRef}
                onRef={setDevRef}
                bench={devBench}
                onBench={setDevBench}
                errors={problems.fields}
              />
              <SideCard
                side="base"
                engines={pickable}
                engine={baseEngine}
                onEngine={changeBaseEngine}
                gitRef={baseRef}
                onRef={setBaseRef}
                bench={baseBench}
                onBench={setBaseBench}
                errors={problems.fields}
              />
            </>
          )}
          {devEngine && (
            <fieldset className="grid gap-2">
              <legend className="mb-2 text-sm font-medium">Preset</legend>
              <div className="flex flex-wrap gap-1.5">
                {[null, ...presetNames].map((name) => (
                  <button
                    key={name ?? ""}
                    type="button"
                    aria-pressed={preset === name}
                    onClick={() => choosePreset(name)}
                    className={cn(
                      "rounded-full px-3 py-1 text-sm ring-1",
                      preset === name
                        ? "bg-violet-500/15 text-violet-700 ring-violet-500 dark:text-violet-300"
                        : "text-muted-foreground ring-border hover:text-foreground",
                    )}
                  >
                    {name ?? "None"}
                  </button>
                ))}
              </div>
              {presetNames.length === 0 && (
                <p className="text-muted-foreground text-xs">{devEngine.name} has no Presets.</p>
              )}
              <Messages errors={problems.fields.preset} />
            </fieldset>
          )}
          <Field label="Title" hint="Optional.">
            {(id) => (
              <Input
                id={id}
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                aria-invalid={problems.fields.title !== undefined}
              />
            )}
          </Field>
          <Messages errors={problems.fields.title} />
          <Field label="Description" hint="Optional.">
            {(id) => (
              <textarea
                id={id}
                rows={3}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                className={textareaClass}
                aria-invalid={problems.fields.description !== undefined}
              />
            )}
          </Field>
          <Messages errors={problems.fields.description} />
          {devEngine && baseEngine && shown && (
            <EligibleWorkers dev={devEngine} base={baseEngine} preview={shown} />
          )}
          <Messages errors={[...problems.rest, ...elsewhere]} />
          <Button type="submit" disabled={mutation.isPending || body === null}>
            Create test
          </Button>
        </div>

        <Card className="min-w-0 gap-0 overflow-hidden py-0">
          <CardContent className="px-0">
            <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2 text-sm">
              <h2 className="font-medium">Settings</h2>
              <span className="text-muted-foreground text-xs">
                Click a value to change it; Enter when done.
              </span>
              {changed.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setOverrides({});
                    setEditing(null);
                  }}
                  className="text-muted-foreground ml-auto text-xs hover:text-amber-600"
                >
                  ↺ Reset all
                </button>
              )}
            </div>
            {changed.length > 0 && (
              <section className="border-b border-amber-500/30" aria-label="Changed from defaults">
                <h3 className="px-3 pt-2 pb-1 text-[11px] tracking-wide text-amber-600 uppercase">
                  Changed from defaults ({changed.length})
                </h3>
                {changed.map(line)}
              </section>
            )}
            <section className="py-1" aria-label="From defaults">
              {grouped(defaults).map(([group, rows]) => (
                <div key={group}>
                  <h3 className="text-muted-foreground px-3 pt-2 pb-1 text-[11px] tracking-wide uppercase">
                    {group}
                  </h3>
                  {rows.map(line)}
                </div>
              ))}
            </section>
          </CardContent>
        </Card>
      </form>
    </>
  );
}

/** A typed bench, or null when the field is blank. */
function benchOf(text: string): number | null {
  const trimmed = text.trim();
  return trimmed === "" ? null : Number(trimmed);
}

/** The Build profiles a side's profile setting may name: those of the side's Engine. */
function profilesFor(path: string, dev: Engine | undefined, base: Engine | undefined): string[] {
  const engine = path === "dev.profile" ? dev : path === "base.profile" ? base : undefined;
  return engine?.build_profiles.map((profile) => profile.name) ?? [];
}

function noticesByField(notices: TestPreview["notices"]): Record<string, string[]> {
  const byField: Record<string, string[]> = {};
  for (const notice of notices) {
    const field = fieldOf(notice.loc);
    if (field) byField[field] = [...(byField[field] ?? []), notice.msg];
  }
  return byField;
}

function Messages({ errors, warning }: { errors: string[] | undefined; warning?: boolean }) {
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

/** A side's Engine, Revision and optional Bench, none of which is a default. */
function SideCard({
  side,
  engines,
  engine,
  onEngine,
  gitRef,
  onRef,
  bench,
  onBench,
  errors,
}: {
  side: Side;
  engines: Engine[];
  engine: Engine;
  onEngine: (slug: string) => void;
  gitRef: string;
  onRef: (ref: string) => void;
  bench: string;
  onBench: (bench: string) => void;
  errors: Record<string, string[]>;
}) {
  const name = side === "dev" ? "Dev" : "Base";
  // Looked up as typed for the commit's Bench: line; Base's defaults to its Engine's.
  const lookedUp = gitRef || (side === "base" ? engine.default_base_ref : "");
  return (
    <fieldset className="bg-card grid gap-3 rounded-xl border p-3">
      <legend className="sr-only">{name}</legend>
      <div className="text-sm font-semibold">{name}</div>
      <Field label={`${name} Engine`}>
        {(id) => (
          <NativeSelect
            id={id}
            value={engine.slug}
            onChange={(event) => onEngine(event.target.value)}
            aria-invalid={errors[`${side}.engine`] !== undefined}
          >
            {engines.map((e) => (
              <option key={e.slug} value={e.slug}>
                {e.name}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <Messages errors={errors[`${side}.engine`]} />
      <Field
        label={`${name} Revision`}
        hint={side === "dev" ? "A branch, tag or commit." : "Defaults to the Engine's Base ref."}
      >
        {(id) => (
          <Input
            id={id}
            key={engine.slug}
            defaultValue={gitRef}
            placeholder={side === "base" ? engine.default_base_ref : undefined}
            required={side === "dev"}
            className="font-mono"
            aria-invalid={errors[`${side}.ref`] !== undefined}
            onBlur={(event) => onRef(event.target.value.trim())}
          />
        )}
      </Field>
      <Messages errors={errors[`${side}.ref`]} />
      <BenchField
        label={`${name} bench`}
        engine={engine.slug}
        gitRef={lookedUp}
        fork={side === "dev"}
        value={bench}
        onChange={onBench}
        invalid={errors[`${side}.bench`] !== undefined}
      />
      <Messages errors={errors[`${side}.bench`]} />
    </fieldset>
  );
}

/**
 * A side's optional bench. It wins over the commit's `Bench:` line, which is looked up
 * once the Revision is typed, with a warning when the two differ.
 */
function BenchField({
  label,
  engine,
  gitRef,
  fork,
  value,
  onChange,
  invalid,
}: {
  label: string;
  engine: string;
  gitRef: string;
  // Looked up as the viewer's Dev Revision: in their fork first.
  fork: boolean;
  value: string;
  onChange: (bench: string) => void;
  invalid: boolean;
}) {
  const [typed, setTyped] = useState(value);
  const revision = useResolveRevision(
    engine,
    { ref: gitRef, fork },
    { query: { enabled: gitRef !== "", retry: false } },
  );
  const looked = gitRef === "" ? null : benchNote(typed, revision.data?.bench);
  const note =
    looked && revision.data?.from_fork
      ? { ...looked, text: `${looked.text} From your fork.` }
      : looked;
  return (
    <Field
      label={label}
      hint={note?.warning ? undefined : (note?.text ?? "Optional. Defaults to the commit's.")}
      warning={note?.warning ? note.text : undefined}
    >
      {(id) => (
        <Input
          id={id}
          type="number"
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          onBlur={() => onChange(typed)}
          className="font-mono"
          aria-invalid={invalid}
        />
      )}
    </Field>
  );
}

/**
 * One setting: its effective value and the layer it comes from, with the whole stack on
 * hover. Clicking the value edits it in place; an edit that finishes becomes an
 * Override, even one equal to the default.
 */
function SettingLine({
  row,
  editor,
  label,
  preview,
  overrides,
  profiles,
  editing,
  errors,
  notices,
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
  editing: boolean;
  errors: string[];
  notices: string[];
  onEdit: () => void;
  onDone: (value: string | number | null | undefined) => void;
  onReset: () => void;
}) {
  const overridden = row.path in overrides;
  const layers = stackWith(preview, row.path, overrides);
  const below = defaultLayer(layers);
  const value = overridden ? overrides[row.path] : below?.value;
  const tag = sourceTag(layers, overridden);
  const shown = preview === undefined && !overridden ? "…" : formatValue(row.path, value);
  const sameAsDefault =
    overridden && below !== undefined && JSON.stringify(below.value) === JSON.stringify(value);
  return (
    <div
      className={cn(
        "group grid gap-1 px-3 py-1 font-mono text-[13px]",
        overridden ? "bg-amber-500/5" : "hover:bg-muted/50",
      )}
      data-testid={`setting-${row.path}`}
    >
      <div className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)_auto] items-center gap-3 sm:grid-cols-[11rem_minmax(0,1fr)_auto]">
        <span className="text-muted-foreground truncate">{label}</span>
        {editing ? (
          <SettingEditor
            editor={editor}
            label={label}
            initial={value}
            profiles={profiles}
            onDone={onDone}
          />
        ) : (
          <button
            type="button"
            onClick={onEdit}
            className="truncate text-left"
            aria-label={`${label}: ${shown}. Change`}
          >
            <span className={overridden ? "text-amber-700 dark:text-amber-300" : undefined}>
              {shown}
            </span>
            {overridden && below !== undefined && (
              <span className="text-muted-foreground ml-2">
                {sameAsDefault ? (
                  "(same as default)"
                ) : (
                  <span className="line-through">{formatValue(row.path, below.value)}</span>
                )}
              </span>
            )}
            <span className="text-muted-foreground ml-2 text-xs opacity-0 group-hover:opacity-100">
              edit
            </span>
          </button>
        )}
        <span className="flex items-center gap-1">
          <span
            title={layers.length > 0 ? stackTitle(row.path, layers) : undefined}
            className={cn(
              "inline-flex shrink-0 items-center rounded px-1.5 py-px font-sans text-[11px] font-medium ring-1",
              TAG_TONES[tag.source],
            )}
            data-testid="source-tag"
          >
            {tag.text}
          </span>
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
 * once, even the default's own value.
 */
function SettingEditor({
  editor,
  label,
  initial,
  profiles,
  onDone,
}: {
  editor: Editor;
  label: string;
  initial: unknown;
  profiles: string[];
  onDone: (value: string | number | null | undefined) => void;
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
  if (editor.kind === "choice" || editor.kind === "profile") {
    const choices =
      editor.kind === "choice"
        ? editor.choices
        : profiles.map((name) => ({ value: name, label: name }));
    return (
      <NativeSelect
        aria-label={label}
        autoFocus
        value=""
        onChange={(event) => onDone(event.target.value)}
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
    <div className="flex items-center gap-2">
      <Input
        aria-label={label}
        autoFocus
        type={editor.kind === "text" ? "text" : "number"}
        step="any"
        value={text}
        placeholder={editor.kind === "nullable" ? editor.none : undefined}
        onChange={(event) => {
          setText(event.target.value);
          setTouched(true);
        }}
        onKeyDown={onKeyDown}
        onBlur={(event) => {
          // Leaving for the none button lets it finish the edit.
          if (!event.relatedTarget?.hasAttribute("data-none")) finish();
        }}
        className="h-7 font-mono text-[13px]"
      />
      {editor.kind === "nullable" && (
        <button
          type="button"
          data-none=""
          onClick={() => onDone(null)}
          className="text-muted-foreground shrink-0 font-sans text-xs whitespace-nowrap hover:text-amber-600"
        >
          {editor.none}
        </button>
      )}
    </div>
  );
}

/**
 * How many active workers could play the test as it resolves, warning (not blocking)
 * when none could, with the requirements each of the others fails.
 */
function EligibleWorkers({
  dev,
  base,
  preview,
}: {
  dev: Engine;
  base: Engine;
  preview: TestPreview;
}) {
  const { settings } = preview;
  const eligibility = useGetEligibility({
    engine: dev.slug,
    base_engine: base.slug === dev.slug ? null : base.slug,
    dev_profile: settings.dev.profile,
    base_profile: settings.base.profile,
    dev_threads: settings.dev.threads,
    base_threads: settings.base.threads,
    syzygy: settings.syzygy,
  });
  if (!eligibility.data) return null;
  const summary = eligibilitySummary(eligibility.data);
  const others = eligibility.data.workers.filter((worker) => worker.unmet.length > 0);
  return (
    <div className="grid gap-2 text-sm" role="status">
      <p className={summary.warning ? "text-amber-600" : "text-muted-foreground"}>{summary.text}</p>
      {others.length > 0 && (
        <details>
          <summary className="text-muted-foreground cursor-pointer">Why the others can't</summary>
          <ul className="mt-2 grid gap-2">
            {others.map((worker) => (
              <li key={worker.id}>
                <span className="font-medium">{worker.name}</span>{" "}
                <span className="text-muted-foreground">({worker.owner})</span>
                <ul className="text-muted-foreground ml-4 list-disc">
                  {worker.unmet.map((unmet) => (
                    <li key={unmet.requirement + unmet.detail}>{unmet.detail}</li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
