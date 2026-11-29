import { useMutation } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { createTest, type TestCreate, useListEngines } from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";

/** Creating a Fixed-games test between two Revisions of one Engine. */
export function NewTest() {
  const engines = useListEngines({ limit: 200 });
  const navigate = useNavigate();
  const [chosen, setChosen] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: (body: TestCreate) => createTest(body),
    onSuccess: async (test) => {
      await navigate({ to: "/tests/$testId", params: { testId: test.id } });
    },
  });
  const items = engines.data?.items ?? [];
  const engine = items.find((e) => e.slug === chosen) ?? items[0];

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate({
      engine: String(form.get("engine")),
      dev_ref: String(form.get("dev_ref")),
      base_ref: String(form.get("base_ref")),
      tc: String(form.get("tc")),
      games: Number(form.get("games")),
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
            <Field label="Engine">
              {(id) => (
                <NativeSelect
                  id={id}
                  name="engine"
                  value={engine?.slug ?? ""}
                  onChange={(event) => setChosen(event.target.value)}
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
                {(id) => <Input id={id} name="dev_ref" required className="font-mono" />}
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
              <Field label="Games" hint="An even number: games are played in pairs.">
                {(id) => (
                  <Input
                    id={id}
                    name="games"
                    type="number"
                    required
                    min={2}
                    step={2}
                    defaultValue={1000}
                  />
                )}
              </Field>
            </div>
            <FormError error={mutation.error} />
            <Button type="submit" disabled={mutation.isPending || engine === undefined}>
              Create test
            </Button>
          </form>
        </CardContent>
      </Card>
    </>
  );
}
