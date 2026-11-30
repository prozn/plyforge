import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { FormEvent } from "react";
import {
  createEngine,
  type EngineCreate,
  getListEnginesQueryKey,
  useListEngines,
} from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";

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
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-muted-foreground text-left">
                  <tr className="border-b">
                    <th className="py-2 pr-4 last:pr-0 font-medium">Name</th>
                    <th className="py-2 pr-4 last:pr-0 font-medium">Repository</th>
                    <th className="py-2 pr-4 last:pr-0 font-medium">Base</th>
                    <th className="py-2 pr-4 last:pr-0 font-medium">Build directory</th>
                  </tr>
                </thead>
                <tbody>
                  {engines.data.items.map((engine) => (
                    <tr key={engine.slug} className="border-b">
                      <td className="py-2 pr-4 last:pr-0 font-medium">{engine.name}</td>
                      <td className="py-2 pr-4 last:pr-0 font-mono text-xs break-all">
                        {engine.repo_url}
                      </td>
                      <td className="py-2 pr-4 last:pr-0 font-mono text-xs">
                        {engine.default_base_ref}
                      </td>
                      <td className="py-2 pr-4 last:pr-0 font-mono text-xs">
                        {engine.build_profiles.find((p) => p.is_default)?.build_dir}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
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
