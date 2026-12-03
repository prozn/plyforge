import { useMutation } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  createTest,
  useGetEligibility,
  useGetEngine,
  useListEngines,
  useResolveRevision,
} from "@/api/generated";
import {
  type BuildProfile,
  EloModel,
  ScaleMethod,
  type SidedSettings,
  type TestDraft,
  TestType,
} from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { FormError } from "./AuthCard";
import { benchNote } from "./benchLabels";
import { eligibilitySummary } from "./eligibilityLabels";
import {
  checksBench,
  type LinkedEngine,
  profileNamed,
  SCALE_METHOD_LABELS,
  startingEngine,
} from "./engineSettings";
import { Field, PageHeader } from "./Field";

// Fishtest's short time control bounds, in normalised Elo.
const DEFAULT_ELO0 = 0;
const DEFAULT_ELO1 = 2;
const DEFAULT_ERROR_RATE = 0.05;
const DEFAULT_GAMES = 1000;

// The server names a rejected field by its key; the form shows it by its label.
const FIELD_LABELS = {
  engine: "Engine",
  ref: "Revision",
  tc: "Time control",
  elo0: "Elo0",
  elo1: "Elo1",
  elo_model: "Bounds in",
  alpha: "α",
  beta: "β",
  profile: "Build profile",
  bench: "Bench",
  scale_method: "Scale by",
  threads: "Threads",
  syzygy: "Syzygy tables",
};

const SYZYGY_PIECES = [3, 4, 5, 6, 7];

const route = getRouteApi("/_app/tests/new");

function testTypeOf(value: string): TestType | undefined {
  return Object.values(TestType).find((type) => type === value);
}

function scaleMethodOf(value: string): ScaleMethod {
  return Object.values(ScaleMethod).find((method) => method === value) ?? ScaleMethod.base;
}

/** A typed bench, or null when the field is blank or hidden. */
function benchOf(value: FormDataEntryValue | null): number | null {
  return value ? Number(value) : null;
}

/** An SPRT's hypotheses and error rates, as Overrides. */
function sprtOf(form: FormData): SidedSettings {
  const model = String(form.get("model"));
  return {
    elo0: Number(form.get("elo0")),
    elo1: Number(form.get("elo1")),
    elo_model: Object.values(EloModel).find((m) => m === model) ?? EloModel.normalized,
    alpha: Number(form.get("alpha")),
    beta: Number(form.get("beta")),
  };
}

/**
 * The Build profile the side's picker shows, as an Override, so the test builds with
 * the profile the form's Bench fields and eligible workers went by, whatever the
 * Engine's defaults name.
 */
function profileOf(profile: BuildProfile | undefined): { profile?: string } {
  return profile === undefined ? {} : { profile: profile.name };
}

/** Creating a Fixed-games or SPRT test between two Revisions of one Engine. */
export function NewTest() {
  // Archived Engines take no new tests.
  const engines = useListEngines({ limit: 200, archived: false });
  const navigate = useNavigate();
  const search = route.useSearch();
  // The Engine picked in the form; until then, the one the link names, if any.
  const [chosen, setChosen] = useState<string | null>(null);
  // Each side's Build profile by name; null is the Engine's default.
  const [devProfileName, setDevProfileName] = useState<string | null>(null);
  const [baseProfileName, setBaseProfileName] = useState<string | null>(null);
  const [type, setType] = useState<TestType>("fixed_games");
  // The Revisions as last typed, for looking up their commits' benches; the Base
  // defaults to the Engine's default Base ref.
  const [devRef, setDevRef] = useState("");
  const [typedBaseRef, setTypedBaseRef] = useState<string | null>(null);
  // Threads per engine, and the Syzygy pieces the test needs, for counting the workers
  // that could play it.
  const [threads, setThreads] = useState(1);
  const [syzygy, setSyzygy] = useState<number | null>(null);
  const mutation = useMutation({
    mutationFn: (body: TestDraft) => createTest(body),
    onSuccess: async (test) => {
      await navigate({ to: "/tests/$testId", params: { testId: test.id } });
    },
  });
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
  const { engine, notice } = startingEngine(pickable, chosen, search.engine, lookup);
  const baseRef = typedBaseRef ?? engine?.default_base_ref ?? "";
  const devProfile = engine && profileNamed(engine, devProfileName);
  const baseProfile = engine && profileNamed(engine, baseProfileName);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const engineSlug = String(form.get("engine"));
    // Every setting the form shows goes as an Override, until the form shows the
    // defaults it would resolve to.
    mutation.mutate({
      type,
      dev: {
        engine: engineSlug,
        ref: String(form.get("dev_ref")),
        bench: benchOf(form.get("dev_bench")),
      },
      base: {
        engine: engineSlug,
        ref: String(form.get("base_ref")),
        bench: benchOf(form.get("base_bench")),
      },
      overrides: {
        tc: String(form.get("tc")),
        // Blank only for an SPRT test with no maximum.
        games: form.get("games") ? Number(form.get("games")) : null,
        ...(type === "sprt" ? sprtOf(form) : {}),
        scale_method: scaleMethodOf(String(form.get("scale_method"))),
        syzygy,
        dev: { threads, ...profileOf(devProfile) },
        base: { threads, ...profileOf(baseProfile) },
      },
    });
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
  if (engines.data && engine === undefined) return null;

  return (
    <>
      <PageHeader title="New test" />
      {notice && (
        <p className="mb-4 max-w-xl text-sm text-amber-600" role="status">
          {notice}
        </p>
      )}
      <Card className="max-w-xl">
        <CardContent>
          <form onSubmit={submit} className="grid gap-4">
            <Field label="Test type">
              {(id) => (
                <NativeSelect
                  id={id}
                  name="type"
                  value={type}
                  onChange={(event) => setType(testTypeOf(event.target.value) ?? type)}
                >
                  <option value="fixed_games">Fixed-games</option>
                  <option value="sprt">SPRT</option>
                </NativeSelect>
              )}
            </Field>
            <Field label="Engine">
              {(id) => (
                <NativeSelect
                  id={id}
                  name="engine"
                  value={engine?.slug ?? ""}
                  onChange={(event) => {
                    setChosen(event.target.value);
                    setTypedBaseRef(null);
                    setDevProfileName(null);
                    setBaseProfileName(null);
                  }}
                >
                  {pickable.map((e) => (
                    <option key={e.slug} value={e.slug}>
                      {e.name}
                    </option>
                  ))}
                </NativeSelect>
              )}
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Dev Revision" hint="A branch, tag or commit.">
                {(id) => (
                  <Input
                    id={id}
                    name="dev_ref"
                    required
                    className="font-mono"
                    onBlur={(event) => setDevRef(event.target.value.trim())}
                  />
                )}
              </Field>
              <Field label="Base Revision">
                {(id) => (
                  <Input
                    id={id}
                    key={engine?.slug}
                    name="base_ref"
                    required
                    defaultValue={engine?.default_base_ref}
                    className="font-mono"
                    onBlur={(event) => setTypedBaseRef(event.target.value.trim())}
                  />
                )}
              </Field>
            </div>
            {engine && engine.build_profiles.length > 1 && (
              <div className="grid gap-4 sm:grid-cols-2">
                <ProfileSelect
                  label="Dev Build profile"
                  engine={engine.slug}
                  profiles={engine.build_profiles.map((p) => p.name)}
                  value={devProfile?.name ?? ""}
                  onChange={setDevProfileName}
                />
                <ProfileSelect
                  label="Base Build profile"
                  engine={engine.slug}
                  profiles={engine.build_profiles.map((p) => p.name)}
                  value={baseProfile?.name ?? ""}
                  onChange={setBaseProfileName}
                />
              </div>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Time control" hint="Seconds plus increment, such as 10+0.1.">
                {(id) => (
                  <Input id={id} name="tc" required defaultValue="10+0.1" className="font-mono" />
                )}
              </Field>
              <Field
                label={type === "sprt" ? "Maximum games" : "Games"}
                hint={
                  type === "sprt"
                    ? "Optional. Without it, the test plays until its verdict."
                    : "An even number: games are played in pairs."
                }
              >
                {(id) => (
                  <Input
                    id={id}
                    key={type}
                    name="games"
                    type="number"
                    required={type === "fixed_games"}
                    defaultValue={type === "sprt" ? undefined : DEFAULT_GAMES}
                  />
                )}
              </Field>
            </div>
            {engine && (checksBench(devProfile) || checksBench(baseProfile)) && (
              <div className="grid gap-4 sm:grid-cols-2">
                {checksBench(devProfile) && (
                  <BenchField
                    key={`dev-${engine.slug}`}
                    label="Dev bench"
                    name="dev_bench"
                    engine={engine.slug}
                    gitRef={devRef}
                    fork
                  />
                )}
                {checksBench(baseProfile) && (
                  <BenchField
                    key={`base-${engine.slug}`}
                    label="Base bench"
                    name="base_bench"
                    engine={engine.slug}
                    gitRef={baseRef}
                    fork={false}
                  />
                )}
              </div>
            )}
            <Field
              label="Scale by"
              hint="Whose bench speed scales the time control to the Reference NPS."
            >
              {(id) => (
                <NativeSelect id={id} name="scale_method" defaultValue="base">
                  {Object.values(ScaleMethod).map((method) => (
                    <option key={method} value={method}>
                      {SCALE_METHOD_LABELS[method]}
                    </option>
                  ))}
                </NativeSelect>
              )}
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Threads" hint="Each engine's Threads, so the threads one game takes.">
                {(id) => (
                  <Input
                    id={id}
                    name="threads"
                    type="number"
                    min={1}
                    required
                    value={threads}
                    onChange={(event) => setThreads(Math.max(1, Number(event.target.value) || 1))}
                  />
                )}
              </Field>
              <Field
                label="Syzygy tables"
                hint="Workers need these to play; games adjudicate with them."
              >
                {(id) => (
                  <NativeSelect
                    id={id}
                    name="syzygy"
                    value={syzygy ?? ""}
                    onChange={(event) =>
                      setSyzygy(event.target.value ? Number(event.target.value) : null)
                    }
                  >
                    <option value="">None</option>
                    {SYZYGY_PIECES.map((pieces) => (
                      <option key={pieces} value={pieces}>
                        {pieces}-piece
                      </option>
                    ))}
                  </NativeSelect>
                )}
              </Field>
            </div>
            {type === "sprt" && <SprtFields />}
            {engine && (
              <EligibleWorkers
                engine={engine.slug}
                devProfile={devProfileName}
                baseProfile={baseProfileName}
                threads={threads}
                syzygy={syzygy}
              />
            )}
            <FormError
              error={mutation.error}
              labels={{ ...FIELD_LABELS, games: type === "sprt" ? "Maximum games" : "Games" }}
            />
            <Button type="submit" disabled={mutation.isPending || engine === undefined}>
              Create test
            </Button>
          </form>
        </CardContent>
      </Card>
    </>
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
}: {
  label: string;
  name: string;
  engine: string;
  gitRef: string;
  // Looked up as the viewer's Dev Revision: in their fork first.
  fork: boolean;
}) {
  const [typed, setTyped] = useState("");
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
          name={name}
          type="number"
          min={0}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          className="font-mono"
        />
      )}
    </Field>
  );
}

/**
 * How many active workers could play the test as set, warning (not blocking) when none
 * could, with the requirements each of the others fails.
 */
function EligibleWorkers({
  engine,
  devProfile,
  baseProfile,
  threads,
  syzygy,
}: {
  engine: string;
  devProfile: string | null;
  baseProfile: string | null;
  threads: number;
  syzygy: number | null;
}) {
  const eligibility = useGetEligibility({
    engine,
    dev_profile: devProfile,
    base_profile: baseProfile,
    dev_threads: threads,
    base_threads: threads,
    syzygy,
  });
  if (!eligibility.data) return null;
  const summary = eligibilitySummary(eligibility.data);
  const others = eligibility.data.workers.filter((worker) => worker.unmet.length > 0);
  return (
    <div className="grid gap-2 text-sm" role="status">
      <p className={summary.warning ? "text-amber-600" : "text-muted-foreground"}>{summary.text}</p>
      {others.length > 0 && (
        <details>
          <summary className="cursor-pointer text-muted-foreground">Why the others can't</summary>
          <ul className="mt-2 grid gap-2">
            {others.map((worker) => (
              <li key={worker.id}>
                <span className="font-medium">{worker.name}</span>{" "}
                <span className="text-muted-foreground">({worker.owner})</span>
                <ul className="ml-4 list-disc text-muted-foreground">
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

/** A side's Build profile; Dev's also gives the test its Reference NPS. */
function ProfileSelect({
  label,
  engine,
  profiles,
  value,
  onChange,
}: {
  label: string;
  engine: string;
  profiles: string[];
  value: string;
  onChange: (name: string) => void;
}) {
  return (
    <Field label={label}>
      {(id) => (
        <NativeSelect
          id={id}
          key={engine}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        >
          {profiles.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </NativeSelect>
      )}
    </Field>
  );
}

/** An SPRT's hypotheses and error rates. */
function SprtFields() {
  return (
    <fieldset className="grid gap-4">
      <legend className="sr-only">SPRT</legend>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Elo0" hint="H0: Dev gains this much.">
          {(id) => (
            <Input
              id={id}
              name="elo0"
              type="number"
              required
              step="any"
              defaultValue={DEFAULT_ELO0}
            />
          )}
        </Field>
        <Field label="Elo1" hint="H1: Dev gains this much.">
          {(id) => (
            <Input
              id={id}
              name="elo1"
              type="number"
              required
              step="any"
              defaultValue={DEFAULT_ELO1}
            />
          )}
        </Field>
        <Field label="Bounds in">
          {(id) => (
            <NativeSelect id={id} name="model" defaultValue="normalized">
              <option value="normalized">Normalised Elo</option>
              <option value="logistic">Logistic Elo</option>
            </NativeSelect>
          )}
        </Field>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="α" hint="The chance of passing when H0 holds.">
          {(id) => (
            <Input
              id={id}
              name="alpha"
              type="number"
              required
              step="any"
              defaultValue={DEFAULT_ERROR_RATE}
            />
          )}
        </Field>
        <Field label="β" hint="The chance of failing when H1 holds.">
          {(id) => (
            <Input
              id={id}
              name="beta"
              type="number"
              required
              step="any"
              defaultValue={DEFAULT_ERROR_RATE}
            />
          )}
        </Field>
      </div>
    </fieldset>
  );
}
