import { keepPreviousData, skipToken, useMutation, useQuery } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useEffect, useState } from "react";
import {
  createPreset,
  createTest,
  getPreviewTestMutationKey,
  previewTest,
  useCloneTest,
  useGetEligibility,
  useGetEngine,
  useListEngines,
  useResolveRevision,
} from "@/api/generated";
import type {
  Engine,
  GetEligibilityParams,
  Network,
  TestClone,
  TestCreate,
  TestDraft,
  TestPreview,
  TestType,
} from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { benchNote } from "./benchLabels";
import { type ClonedEngine, changedSince, cloneInputs, settleClone } from "./defaultsLayers";
import { useEngineSaved } from "./EngineDefaults";
import { eligibilitySummary } from "./eligibilityLabels";
import { type LinkedEngine, mayEditEngine, startingEngine } from "./engineSettings";
import { Field, PageHeader } from "./Field";
import {
  BLANK_SIDES,
  draftOverrides,
  draftSide,
  type Editing,
  type Edits,
  editorOf,
  effectiveValue,
  fieldErrors,
  fieldOf,
  grouped,
  isNetworkPath,
  labelOf,
  type Overrides,
  overridesOf,
  presetNotes,
  recall,
  referenceNpsNote,
  remember,
  type SettingPath,
  type SettingRow,
  type Side,
  type SideInputs,
  type Sides,
  splitRows,
  stackWith,
  withEngine,
  withOverride,
  withoutOverride,
  withSide,
} from "./newTestForm";
import { Messages, SettingLine } from "./SettingLine";
import { TestTypeToggle } from "./TestTypeToggle";
import { useBooks } from "./useBooks";
import { useNetworks } from "./useNetworks";

const route = getRouteApi("/_app/tests/new");

// The form's fields apart from the settings, which a server message may name.
const SIDE_FIELDS = ["engine", "ref", "bench"];
const OTHER_FIELDS = ["preset", "title", "description"];

const textareaClass =
  "placeholder:text-muted-foreground dark:bg-input/30 border-input w-full min-w-0 rounded-md border bg-transparent px-3 py-2 text-base shadow-xs outline-none md:text-sm focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]";

/**
 * Creating a test: its type, each side's Engine, Revision and optional Bench, a Preset of
 * Dev's Engine, and a title and description. Every other setting comes from the
 * defaults stack, which the server resolves as the form changes; the author changes one
 * in place, as an Override. A clone starts from another test's draft.
 */
export function NewTest() {
  const search = route.useSearch();
  if (search.clone === undefined) return <NewTestForm />;
  return <ClonedTest key={search.clone} testId={search.clone} />;
}

/** The form opened on a test's clone, once the clone has loaded. */
function ClonedTest({ testId }: { testId: number }) {
  const clone = useCloneTest(testId, {
    // Each clone resolves afresh, as its Revisions may have moved; the form takes the
    // draft once, so a later refetch changes nothing.
    query: { retry: false, gcTime: 0, refetchOnWindowFocus: false },
  });
  if (clone.error) {
    return (
      <>
        <PageHeader title="New test" />
        <Messages errors={[clone.error.detail ?? clone.error.title]} />
      </>
    );
  }
  if (!clone.data) return null;
  return <NewTestForm clone={{ testId, draft: clone.data }} />;
}

function NewTestForm({ clone }: { clone?: { testId: number; draft: TestClone } }) {
  // Archived Engines take no new tests.
  const engines = useListEngines({ limit: 200, archived: false });
  const books = useBooks();
  const navigate = useNavigate();
  const search = route.useSearch();
  const { me } = route.useRouteContext();
  const [remembered] = useState(() => recall(me.username));
  const [cloned] = useState(() => (clone ? cloneInputs(clone.draft) : null));
  const [type, setType] = useState<TestType>(cloned?.type ?? "fixed_games");
  // Each side's Revision and Bench as of leaving their fields, and its Engine once picked.
  // A clone's Dev Engine starts as a link's would, so an archived one is noticed.
  const [sides, setSides] = useState<Sides>(() =>
    cloned ? withSide(cloned.sides, "dev", { engine: null }) : BLANK_SIDES,
  );
  // Undefined until picked: the remembered one, if Dev's Engine still has it.
  const [presetChosen, setPresetChosen] = useState<string | null | undefined>(
    cloned ? cloned.preset : undefined,
  );
  const [edits, setEdits] = useState<Edits>(cloned?.edits ?? {});
  const [editing, setEditing] = useState<Editing | null>(null);
  const [title, setTitle] = useState(cloned?.title ?? "");
  const [description, setDescription] = useState(cloned?.description ?? "");

  const items = engines.data?.items ?? [];
  // The form starts on the clone's Dev Engine, the Engine the link names or, without
  // either, the viewer's last Dev Engine. Any may be beyond the list's first page,
  // renamed or archived.
  const starting = clone
    ? clone.draft.type === "spsa"
      ? clone.draft.engine
      : clone.draft.dev.engine
    : (search.engine ?? remembered?.engine);
  const listed = items.some((e) => e.slug === starting);
  const linked = useGetEngine(starting ?? "", {
    query: {
      enabled: engines.data !== undefined && starting !== undefined && !listed,
      retry: false,
    },
  });
  // A clone's Base Engine may be beyond the list's first page too.
  const cloneBase = clone && clone.draft.type !== "spsa" ? clone.draft.base.engine : undefined;
  const baseListed = items.some((e) => e.slug === cloneBase);
  const linkedBase = useGetEngine(cloneBase ?? "", {
    query: {
      enabled: engines.data !== undefined && cloneBase !== undefined && !baseListed,
      retry: false,
    },
  });
  const lookup: LinkedEngine = linked.data ?? (linked.isError ? "missing" : "loading");
  // The picker holds the first page of Engines, plus linked ones beyond it.
  const extra = [linked.data, linkedBase.data].filter(
    (e): e is Engine =>
      e !== undefined && e.archived_at === null && !items.some((i) => i.slug === e.slug),
  );
  const pickable = [...new Map([...extra, ...items].map((e) => [e.slug, e])).values()];
  const { engine: devEngine, notice: linkNotice } = startingEngine(
    pickable,
    sides.dev.engine,
    starting,
    lookup,
  );
  const baseEngine = pickable.find((e) => e.slug === sides.base.engine) ?? devEngine;
  const devNetworks = useNetworks(devEngine?.slug);
  const baseNetworks = useNetworks(baseEngine?.slug);
  // A remembered Engine that has gone needs no word: the form starts on another. A
  // clone says what it had to change.
  const [replaced, setReplaced] = useState<string[]>([]);
  const notice = clone || search.engine === undefined ? null : linkNotice;
  const presetNames = devEngine?.presets.map((p) => p.name) ?? [];
  // The Engines a clone's sides play once looked up: the original's, perhaps renamed,
  // or another where the original's takes no new tests.
  const devCloned: ClonedEngine | undefined =
    clone && devEngine
      ? { engine: devEngine, same: listed || linked.data?.archived_at === null }
      : undefined;
  const linkedBaseLive = linkedBase.data?.archived_at === null ? linkedBase.data : undefined;
  const baseLookedUp = baseListed || linkedBase.data !== undefined || linkedBase.isError;
  const baseCloned: ClonedEngine | undefined =
    !clone || clone.draft.type === "spsa" || !devEngine || !baseLookedUp
      ? undefined
      : baseListed
        ? { engine: pickable.find((e) => e.slug === cloneBase) ?? devEngine, same: true }
        : { engine: linkedBaseLive ?? devEngine, same: linkedBaseLive !== undefined };
  // Until its Engines are looked up, a clone neither previews nor creates.
  const [settled, setSettled] = useState(clone === undefined);
  useEffect(() => {
    if (settled || !clone || !devCloned) return;
    if (clone.draft.type !== "spsa" && !baseCloned) return;
    setSettled(true);
    const next = settleClone(clone.draft, { sides, edits }, devCloned, baseCloned);
    setSides(next.sides);
    setEdits(next.edits);
    setPresetChosen(next.preset);
    setReplaced(next.notes);
  }, [settled, clone, devCloned, baseCloned, sides, edits]);
  const preset =
    presetChosen !== undefined
      ? presetChosen
      : remembered?.engine === devEngine?.slug && presetNames.includes(remembered?.preset ?? "")
        ? (remembered?.preset ?? null)
        : null;

  const draftWith = (given: Sides): TestDraft | null => {
    if (!settled || !devEngine || !baseEngine) return null;
    if (type === "spsa") {
      const { ref, bench } = draftSide(given.dev, devEngine.slug);
      return {
        type: "spsa",
        engine: devEngine.slug,
        ref,
        bench,
        preset,
        overrides: draftOverrides(edits, "spsa"),
        ...(clone && { clone_of: clone.testId }),
      };
    }
    return {
      type,
      dev: draftSide(given.dev, devEngine.slug),
      base: draftSide(given.base, baseEngine.slug),
      preset,
      overrides: draftOverrides(edits, type),
      ...(clone && { clone_of: clone.testId }),
    };
  };
  const draft = draftWith(sides);
  const preview = useQuery({
    queryKey: [...getPreviewTestMutationKey(), draft],
    // Each preview keeps the draft it resolved, so what it shows pairs with its Engines.
    queryFn: draft ? async () => ({ preview: await previewTest(draft), draft }) : skipToken,
    placeholderData: keepPreviousData,
    retry: false,
  });
  // The last preview that resolved, with the draft it resolved, shown while a later
  // draft has problems or is still resolving.
  const [resolved, setResolved] = useState<{ preview: TestPreview; draft: TestDraft }>();
  useEffect(() => {
    if (preview.data) setResolved(preview.data);
  }, [preview.data]);
  const shown = resolved?.preview;

  const mutation = useMutation({
    mutationFn: (submitted: TestCreate) => createTest(submitted),
    onSuccess: async (test, submitted) => {
      remember(me.username, {
        engine: submitted.type === "spsa" ? submitted.engine : submitted.dev.engine,
        preset: submitted.preset ?? null,
      });
      await navigate({ to: "/tests/$testId", params: { testId: test.id } });
    },
  });
  // A failed create's problems stand until the draft changes; then the preview's do.
  const submittedNow =
    mutation.isError &&
    draft !== null &&
    JSON.stringify(mutation.variables) === JSON.stringify(creating(draft, title, description));
  // Keep the previous preview's error while a later draft is still resolving, so the
  // error banner doesn't vanish mid-click when a field blurs.
  const [previewError, setPreviewError] = useState<Error | null>(null);
  useEffect(() => {
    if (!preview.isPending) setPreviewError(preview.error);
  }, [preview.isPending, preview.error]);
  const problems = fieldErrors(submittedNow ? mutation.error : previewError);
  const notices = noticesByField(preview.data?.preview.notices ?? []);
  // The settings shown are the last that resolved; the current draft's didn't, or
  // haven't yet.
  const failed = previewError !== null && shown !== undefined;
  const stale = failed || preview.isPlaceholderData;

  const engineSaved = useEngineSaved();
  const savePreset = useMutation({
    mutationFn: ({ engine, name }: { engine: string; name: string }) =>
      createPreset(
        engine,
        type === "spsa"
          ? { name, settings: draftOverrides(edits, "spsa") }
          : { name, overrides: draftOverrides(edits, type) },
      ),
    onSuccess: engineSaved,
  });

  function saveAsPreset(engine: Engine, overrides: Overrides) {
    const notes = presetNotes(overrides, new Set(devNetworks.map((n) => n.sha256)));
    const name = window.prompt(
      `Save these Overrides as a Preset of ${engine.name}, named:` +
        notes.map((note) => `\n\n${note}`).join(""),
    );
    if (name?.trim()) savePreset.mutate({ engine: engine.slug, name: name.trim() });
  }

  function pickEngine(side: Side, slug: string) {
    const next = withEngine(sides, edits, side, slug);
    setSides(next.sides);
    setEdits(next.edits);
    if (side === "base") return;
    // A Preset belongs to Dev's Engine.
    const engine = pickable.find((e) => e.slug === slug);
    const kept = engine?.presets.some((p) => p.name === preset) ? preset : null;
    setPresetChosen(kept);
    remember(me.username, { engine: slug, preset: kept });
  }

  function choosePreset(name: string | null) {
    setPresetChosen(name);
    if (devEngine) remember(me.username, { engine: devEngine.slug, preset: name });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Enter in a Revision or Bench field submits before the field is left, so take
    // them as they stand.
    const form = new FormData(event.currentTarget);
    let typed = sides;
    if (type === "spsa") {
      typed = withSide(typed, "dev", {
        ref: String(form.get("ref") ?? ""),
        bench: String(form.get("bench") ?? ""),
      });
    } else {
      for (const side of ["dev", "base"] as const) {
        typed = withSide(typed, side, {
          ref: String(form.get(`${side}_ref`) ?? ""),
          bench: String(form.get(`${side}_bench`) ?? ""),
        });
      }
    }
    setSides(typed);
    const submitted = draftWith(typed);
    if (submitted) mutation.mutate(creating(submitted, title, description));
  }

  if (engines.data && items.length === 0) {
    return (
      <>
        <PageHeader title="New test" />
        <p className="text-sm">
          Register an Engine first, on the{" "}
          <Link to="/settings/engines" className="underline">
            Engines
          </Link>{" "}
          page.
        </p>
      </>
    );
  }

  // Still looking up the Engine the link names.
  if (engines.data && devEngine === undefined) return null;

  const { changed, defaults } = splitRows(type, edits, editing);
  const overrides = overridesOf(edits, type);
  const shownPaths = new Set([
    ...changed.map((row) => row.path),
    ...defaults.map((row) => row.path),
    ...(type === "spsa"
      ? SIDE_FIELDS
      : (["dev", "base"] as const).flatMap((side) => SIDE_FIELDS.map((f) => `${side}.${f}`))),
    ...OTHER_FIELDS,
  ]);
  // Messages naming a field the form doesn't show go with the others.
  const elsewhere = Object.entries(problems.fields)
    .filter(([field]) => !shownPaths.has(field))
    .flatMap(([field, messages]) => messages.map((m) => `${field}: ${m}`));
  // The effective value of a setting as shown, for a clone to compare with its original.
  const effective = (path: SettingPath) =>
    effectiveValue(stackWith(shown, path, overrides), path, overrides);
  const changedFrom = (path: SettingPath) => {
    if (!clone) return undefined;
    const changed = changedSince(clone.draft.original, path, effective(path));
    return changed && { ...changed, test: clone.testId };
  };
  const flagged = clone ? [...changed, ...defaults].filter((row) => changedFrom(row.path)) : [];
  const npsChanged =
    clone && shown
      ? changedSince(clone.draft.original, "reference_nps", shown.settings.reference_nps)
      : undefined;
  const baseRefChanged =
    clone && clone.draft.type !== "spsa" && shown && "base" in shown.settings
      ? changedSince(clone.draft.original, "base.ref", shown.settings.base.ref)
      : undefined;
  const line = (row: SettingRow) => (
    <SettingLine
      key={row.path}
      row={row}
      editor={editorOf(row, type)}
      label={labelOf(row, type)}
      preview={shown}
      overrides={overrides}
      profiles={profilesFor(row.path, devEngine, baseEngine)}
      books={books}
      networks={networksFor(row.path, devNetworks, baseNetworks)}
      editing={editing?.path === row.path}
      errors={problems.fields[row.path] ?? []}
      notices={notices[row.path] ?? []}
      changed={changedFrom(row.path)}
      onEdit={() => setEditing({ path: row.path, wasChanged: row.path in overrides })}
      onDone={(value) => {
        if (value !== undefined) setEdits(withOverride(edits, row.path, type, value));
        setEditing(null);
      }}
      onReset={() => setEdits(withoutOverride(edits, row.path, type))}
    />
  );

  return (
    <>
      <PageHeader title="New test" />
      {clone && (
        <div className="mb-4 grid max-w-xl gap-1 text-sm" role="status" data-testid="clone-note">
          <p>
            A clone of{" "}
            <Link
              to="/tests/$testId"
              params={{ testId: clone.testId }}
              className="underline underline-offset-2"
            >
              test #{clone.testId}
            </Link>
            , with its {clone.draft.type === "spsa" ? "Revision" : "Revisions"}, Preset and
            Overrides, resolved against today's defaults.
          </p>
          {flagged.length > 0 && (
            <p className="text-rose-600">
              {flagged.length === 1 ? "1 setting differs" : `${flagged.length} settings differ`}{" "}
              from #{clone.testId}'s, marked beside each.
            </p>
          )}
          {npsChanged && shown && (
            <p className="text-rose-600">
              {referenceNpsNote(
                shown.settings.tc,
                shown.settings.reference_nps,
                Number(npsChanged.was),
                clone.testId,
              )}
            </p>
          )}
          {baseRefChanged && shown && "base" in shown.settings && (
            <p className="text-rose-600">
              Base's Revision is now {shown.settings.base.ref}, its Engine's default; #
              {clone.testId} played {String(baseRefChanged.was)}.
            </p>
          )}
        </div>
      )}
      {[notice, ...replaced].map(
        (text) =>
          text && (
            <p key={text} className="mb-4 max-w-xl text-sm text-amber-600" role="status">
              {text}
            </p>
          ),
      )}
      <form onSubmit={submit} className="grid items-start gap-6 lg:grid-cols-[22rem_1fr]">
        <div className="grid min-w-0 gap-4">
          <fieldset className="grid gap-2">
            <legend className="mb-2 text-sm font-medium">Test type</legend>
            <TestTypeToggle value={type} onChange={setType} />
          </fieldset>
          {devEngine &&
            baseEngine &&
            (type === "spsa" ? (
              <SideCard
                key="single"
                side="single"
                engines={pickable}
                engine={devEngine}
                value={sides.dev}
                onEngine={(slug) => pickEngine("dev", slug)}
                onChange={(change) => setSides(withSide(sides, "dev", change))}
                errors={problems.fields}
              />
            ) : (
              (["dev", "base"] as const).map((side) => (
                <SideCard
                  key={side}
                  side={side}
                  engines={pickable}
                  engine={side === "dev" ? devEngine : baseEngine}
                  value={sides[side]}
                  onEngine={(slug) => pickEngine(side, slug)}
                  onChange={(change) => setSides(withSide(sides, side, change))}
                  errors={problems.fields}
                />
              ))
            ))}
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
                <p className="text-muted-foreground text-xs [overflow-wrap:anywhere]">
                  {devEngine.name} has no Presets.
                </p>
              )}
              <Messages errors={problems.fields.preset} />
              {mayEditEngine(devEngine, me) && Object.keys(overrides).length > 0 && (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <button
                    type="button"
                    disabled={savePreset.isPending}
                    onClick={() => saveAsPreset(devEngine, overrides)}
                    className="text-muted-foreground underline underline-offset-2 hover:text-violet-600"
                  >
                    Save as Preset…
                  </button>
                  {savePreset.isSuccess && (
                    <span className="text-muted-foreground" role="status">
                      Saved as {savePreset.variables.name}.
                    </span>
                  )}
                </div>
              )}
              <Messages errors={savePreset.error ? [savePreset.error.message] : undefined} />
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
          {resolved && <EligibleWorkers {...resolved} stale={stale} />}
          <Messages errors={[...problems.rest, ...elsewhere]} />
          <Button type="submit" disabled={mutation.isPending || draft === null}>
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
              {Object.keys(edits).length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setEdits({});
                    setEditing(null);
                  }}
                  className="text-muted-foreground ml-auto text-xs hover:text-amber-600"
                >
                  ↺ Reset all
                </button>
              )}
            </div>
            {failed && (
              <p className="border-b px-3 py-2 text-xs text-amber-600" role="status">
                As the settings last resolved. Fix the problems marked to see them as they are now.
              </p>
            )}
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

/**
 * The test to create from a draft, with the author's own words. A blank Dev Revision
 * (or Revision for SPSA) goes as typed, for the server to say it's needed beside the
 * field.
 */
function creating(draft: TestDraft, title: string, description: string): TestCreate {
  if (draft.type === "spsa") {
    return { ...draft, ref: draft.ref ?? "", title, description };
  }
  return { ...draft, dev: { ...draft.dev, ref: draft.dev.ref ?? "" }, title, description };
}

/** The Build profiles a side's profile setting may name: those of the side's Engine. */
function profilesFor(
  path: SettingPath,
  dev: Engine | undefined,
  base: Engine | undefined,
): string[] {
  const engine =
    path === "profile" || path === "dev.profile" ? dev : path === "base.profile" ? base : undefined;
  return engine?.build_profiles.map((profile) => profile.name) ?? [];
}

/** The Networks a side's Network setting may name: those of the side's Engine. */
function networksFor(
  path: SettingPath,
  dev: readonly Network[],
  base: readonly Network[],
): readonly Network[] {
  if (!isNetworkPath(path)) return [];
  return path === "base.network" ? base : dev;
}

function noticesByField(notices: TestPreview["notices"]): Record<string, string[]> {
  const byField: Record<string, string[]> = {};
  for (const notice of notices) {
    const field = fieldOf(notice.loc);
    if (field) byField[field] = [...(byField[field] ?? []), notice.msg];
  }
  return byField;
}

/** An Engine, Revision and optional Bench card, for one side or a shared SPSA test. */
function SideCard({
  side,
  engines,
  engine,
  value,
  onEngine,
  onChange,
  errors,
}: {
  side: Side | "single";
  engines: Engine[];
  // The Engine as the form resolved it.
  engine: Engine;
  value: SideInputs;
  onEngine: (slug: string) => void;
  // A Revision or Bench as of leaving its field.
  onChange: (change: Partial<SideInputs>) => void;
  errors: Record<string, string[]>;
}) {
  const single = side === "single";
  const name = single ? "Engine" : side === "dev" ? "Dev" : "Base";
  const prefix = single ? "" : `${side}.`;
  const formPrefix = single ? "" : `${side}_`;
  // Looked up as typed for the commit's Bench: line; Base's defaults to its Engine's.
  const lookedUp = value.ref || (side === "base" ? engine.default_base_ref : "");
  return (
    <fieldset className="bg-card grid gap-3 rounded-xl border p-3">
      <legend className="sr-only">{name}</legend>
      {!single && <div className="text-sm font-semibold">{name}</div>}
      <Field label={single ? "Engine" : `${name} Engine`}>
        {(id) => (
          <NativeSelect
            id={id}
            value={engine.slug}
            onChange={(event) => onEngine(event.target.value)}
            aria-invalid={errors[`${prefix}engine`] !== undefined}
          >
            {engines.map((e) => (
              <option key={e.slug} value={e.slug}>
                {e.name}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <Messages errors={errors[`${prefix}engine`]} />
      <Field
        label={single ? "Revision" : `${name} Revision`}
        hint={side === "base" ? "Defaults to the Engine's Base ref." : "A branch, tag or commit."}
      >
        {(id) => (
          <Input
            id={id}
            key={engine.slug}
            name={`${formPrefix}ref`}
            defaultValue={value.ref}
            placeholder={side === "base" ? engine.default_base_ref : undefined}
            required={side !== "base"}
            className="font-mono"
            aria-invalid={errors[`${prefix}ref`] !== undefined}
            onBlur={(event) => onChange({ ref: event.target.value.trim() })}
          />
        )}
      </Field>
      <Messages errors={errors[`${prefix}ref`]} />
      <BenchField
        // Restarts from the Bench as kept when its Engine changes: Base's goes with
        // its Engine's commit, and a clone's replaced Dev Engine drops its.
        key={`${side}:${engine.slug}`}
        label={single ? "Bench" : `${name} bench`}
        name={`${formPrefix}bench`}
        engine={engine.slug}
        gitRef={lookedUp}
        fork={side !== "base"}
        value={value.bench}
        onChange={(bench) => onChange({ bench })}
        invalid={errors[`${prefix}bench`] !== undefined}
      />
      <Messages errors={errors[`${prefix}bench`]} />
    </fieldset>
  );
}

/**
 * A side's optional bench. It wins over the commit's `Bench:` line, which is looked up
 * once the Revision is typed, with a warning when the two differ.
 */
function BenchField({
  label,
  name,
  engine,
  gitRef,
  fork,
  value,
  onChange,
  invalid,
}: {
  label: string;
  name: string;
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
          step="any"
          name={name}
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

function eligibilityParams(draft: TestDraft, preview: TestPreview): GetEligibilityParams {
  const { settings } = preview;
  const devEngine = draft.type === "spsa" ? draft.engine : draft.dev.engine;
  const baseEngine = draft.type === "spsa" ? draft.engine : draft.base.engine;
  const dev = "dev" in settings ? settings.dev : settings;
  const base = "base" in settings ? settings.base : settings;
  return {
    engine: devEngine,
    base_engine: baseEngine === devEngine ? null : baseEngine,
    dev_profile: dev.profile,
    base_profile: base.profile,
    dev_threads: dev.threads,
    base_threads: base.threads,
    dev_hash: dev.hash,
    base_hash: base.hash,
    syzygy: settings.syzygy,
  };
}

/**
 * How many active workers could play the test as it resolves, warning (not blocking)
 * when none could, with the requirements each of the others fails.
 */
function EligibleWorkers({
  preview,
  draft,
  stale,
}: {
  preview: TestPreview;
  // The draft the preview resolved, for its Engines.
  draft: TestDraft;
  // Counted for the settings as they last resolved, not the current draft's.
  stale: boolean;
}) {
  const eligibility = useGetEligibility(eligibilityParams(draft, preview));
  if (!eligibility.data) return null;
  const summary = eligibilitySummary(eligibility.data);
  const others = eligibility.data.workers.filter((worker) => worker.unmet.length > 0);
  return (
    <div className={cn("grid gap-2 text-sm", stale && "opacity-60")} role="status">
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
