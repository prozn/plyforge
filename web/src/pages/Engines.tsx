import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { FormEvent } from "react";
import {
  createEngine,
  type Engine,
  type EngineCreate,
  getListEnginesQueryKey,
  useListEngines,
} from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";

function defaultProfile(engine: Engine) {
  return engine.build_profiles.find((p) => p.is_default);
}

/** The Engines list, with the form that registers a new one. */
export function Engines() {
  const engines = useListEngines();
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (body: EngineCreate) => createEngine(body),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: getListEnginesQueryKey() });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    mutation.mutate(
      {
        name: String(form.get("name")),
        repo_url: String(form.get("repo_url")),
        default_base_ref: String(form.get("default_base_ref")),
        build_dir: String(form.get("build_dir")),
        reference_nps: Number(form.get("reference_nps")),
        check_bench: form.get("check_bench") === "on",
      },
      { onSuccess: () => formElement.reset() },
    );
  }

  return (
    <>
      <PageHeader title="Engines" />
      <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
        <section>
          {engines.data?.items.length === 0 && (
            <p className="text-muted-foreground text-sm">No Engines yet. Register one to start.</p>
          )}
          {engines.data && engines.data.items.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Repository</TableHead>
                  <TableHead>Base</TableHead>
                  <TableHead>Build directory</TableHead>
                  <TableHead className="text-right">Reference NPS</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {engines.data.items.map((engine) => (
                  <TableRow key={engine.slug}>
                    <TableCell className="font-medium">{engine.name}</TableCell>
                    <TableCell className="font-mono text-xs break-all">{engine.repo_url}</TableCell>
                    <TableCell className="font-mono text-xs">{engine.default_base_ref}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {defaultProfile(engine)?.build_dir}
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs tabular-nums">
                      {(
                        defaultProfile(engine)?.reference_nps ?? engine.reference_nps
                      ).toLocaleString()}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </section>
        <Card>
          <CardHeader>
            <CardTitle>
              <h2>Register an Engine</h2>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="grid gap-4">
              <Field label="Name">
                {(id) => <Input id={id} name="name" required maxLength={64} />}
              </Field>
              <Field label="Repository URL" hint="Any git URL the instance can clone.">
                {(id) => (
                  <Input
                    id={id}
                    name="repo_url"
                    required
                    placeholder="https://github.com/you/engine"
                  />
                )}
              </Field>
              <Field label="Default Base ref">
                {(id) => <Input id={id} name="default_base_ref" required defaultValue="main" />}
              </Field>
              <Field label="Build directory" hint="Where make runs, relative to the repository.">
                {(id) => <Input id={id} name="build_dir" required defaultValue="." />}
              </Field>
              <Field
                label="Reference NPS"
                hint="The bench speed time controls are scaled to, per game slot."
              >
                {(id) => (
                  <Input
                    id={id}
                    name="reference_nps"
                    type="number"
                    required
                    min={1}
                    defaultValue={1_000_000}
                  />
                )}
              </Field>
              <div className="flex items-start gap-2">
                <input
                  id="check-bench"
                  name="check_bench"
                  type="checkbox"
                  defaultChecked
                  className="mt-0.5 size-4"
                />
                <div className="grid gap-1">
                  <Label htmlFor="check-bench">Check bench against the commit</Label>
                  <p className="text-muted-foreground text-xs">
                    Tests then need each side's bench, typed or from its commit's Bench: line. Off,
                    the first bench a worker reports is the one expected.
                  </p>
                </div>
              </div>
              <FormError error={mutation.error} />
              <Button type="submit" disabled={mutation.isPending}>
                {mutation.isPending ? "Cloning…" : "Register Engine"}
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
