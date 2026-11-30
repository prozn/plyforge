import { useMutation } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  createTest,
  EloModel,
  type Engine,
  ScaleMethod,
  type SprtCreate,
  type TestCreate,
  TestType,
  useListEngines,
  useResolveRevision,
} from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { FormError } from "./AuthCard";
import { benchNote } from "./benchLabels";
import { Field, PageHeader } from "./Field";

// Fishtest's short time control bounds, in normalised Elo.
const DEFAULT_ELO0 = 0;
const DEFAULT_ELO1 = 2;
const DEFAULT_ERROR_RATE = 0.05;
const DEFAULT_GAMES = 1000;

// The server names a rejected field by its key; the form shows it by its label.
const FIELD_LABELS = {
  engine: "Engine",
  dev_ref: "Dev Revision",
  base_ref: "Base Revision",
  tc: "Time control",
  elo0: "Elo0",
  elo1: "Elo1",
  model: "Bounds in",
  alpha: "α",
  beta: "β",
  dev_bench: "Dev bench",
  base_bench: "Base bench",
  scale_method: "Scale by",
};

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

/** Whether the Engine's default Build profile checks benches against the commit. */
function checksBench(engine: Engine | undefined): boolean {
  return engine?.build_profiles.find((p) => p.is_default)?.check_bench ?? true;
}

function sprtOf(form: FormData): SprtCreate {
  const model = String(form.get("model"));
  return {
    elo0: Number(form.get("elo0")),
    elo1: Number(form.get("elo1")),
    model: Object.values(EloModel).find((m) => m === model) ?? EloModel.normalized,
    alpha: Number(form.get("alpha")),
    beta: Number(form.get("beta")),
  };
}

/** Creating a Fixed-games or SPRT test between two Revisions of one Engine. */
export function NewTest() {
  const engines = useListEngines({ limit: 200 });
  const navigate = useNavigate();
  const [chosen, setChosen] = useState<string | null>(null);
  const [type, setType] = useState<TestType>("fixed_games");
  // The Revisions as last typed, for looking up their commits' benches; the Base
  // defaults to the Engine's default Base ref.
  const [devRef, setDevRef] = useState("");
  const [typedBaseRef, setTypedBaseRef] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: (body: TestCreate) => createTest(body),
    onSuccess: async (test) => {
      await navigate({ to: "/tests/$testId", params: { testId: test.id } });
    },
  });
  const items = engines.data?.items ?? [];
  const engine = items.find((e) => e.slug === chosen) ?? items[0];
  const baseRef = typedBaseRef ?? engine?.default_base_ref ?? "";
  const checkBench = checksBench(engine);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate({
      type,
      engine: String(form.get("engine")),
      dev_ref: String(form.get("dev_ref")),
      base_ref: String(form.get("base_ref")),
      tc: String(form.get("tc")),
      // Blank only for an SPRT test with no maximum.
      games: form.get("games") ? Number(form.get("games")) : null,
      sprt: type === "sprt" ? sprtOf(form) : null,
      dev_bench: benchOf(form.get("dev_bench")),
      base_bench: benchOf(form.get("base_bench")),
      scale_method: scaleMethodOf(String(form.get("scale_method"))),
    });
  }

  if (engines.data && engine === undefined) {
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

  return (
    <>
      <PageHeader title="New test" />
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
                  }}
                >
                  {items.map((e) => (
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
            {checkBench && engine && (
              <div className="grid gap-4 sm:grid-cols-2">
                <BenchField
                  key={engine.slug}
                  label="Dev bench"
                  name="dev_bench"
                  engine={engine.slug}
                  gitRef={devRef}
                />
                <BenchField
                  key={engine.slug}
                  label="Base bench"
                  name="base_bench"
                  engine={engine.slug}
                  gitRef={baseRef}
                />
              </div>
            )}
            <Field
              label="Scale by"
              hint="Whose bench speed scales the time control to the Reference NPS."
            >
              {(id) => (
                <NativeSelect id={id} name="scale_method" defaultValue="base">
                  <option value="base">Base</option>
                  <option value="dev">Dev</option>
                  <option value="mean">Mean of both</option>
                </NativeSelect>
              )}
            </Field>
            {type === "sprt" && <SprtFields />}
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
}: {
  label: string;
  name: string;
  engine: string;
  gitRef: string;
}) {
  const [typed, setTyped] = useState("");
  const revision = useResolveRevision(
    engine,
    { ref: gitRef },
    { query: { enabled: gitRef !== "", retry: false } },
  );
  const note = gitRef === "" ? null : benchNote(typed, revision.data?.bench);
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
