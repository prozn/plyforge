import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { FormEvent } from "react";
import {
  createWorkerToken,
  getListWorkerTokensQueryKey,
  useListWorkerTokens,
  type WorkerTokenCreate,
} from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";

function formatTime(value: string | null): string {
  return value === null ? "Never" : new Date(value).toLocaleString();
}

/** The member's worker tokens. A new token's secret is shown once, with the command to use it. */
export function WorkerTokens() {
  const tokens = useListWorkerTokens();
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (body: WorkerTokenCreate) => createWorkerToken(body),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: getListWorkerTokensQueryKey() });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    mutation.mutate({ label: String(form.get("label")) }, { onSuccess: () => formElement.reset() });
  }

  return (
    <>
      <PageHeader title="Worker tokens" />
      <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
        <section className="grid content-start gap-4">
          {mutation.data && (
            <div className="rounded-md border p-4 text-sm" role="status">
              <p className="font-medium">
                Copy the token for “{mutation.data.label}” now: it won't be shown again.
              </p>
              <pre className="bg-muted mt-2 overflow-x-auto rounded p-3 font-mono text-xs">
                {`uvx plyforge-worker --url ${window.location.origin} --token ${mutation.data.token}`}
              </pre>
            </div>
          )}
          {tokens.data?.items.length === 0 && (
            <p className="text-muted-foreground text-sm">No worker tokens yet.</p>
          )}
          {tokens.data && tokens.data.items.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-muted-foreground text-left">
                  <tr className="border-b">
                    <th className="py-2 pr-4 last:pr-0 font-medium">Label</th>
                    <th className="py-2 pr-4 last:pr-0 font-medium">Created</th>
                    <th className="py-2 pr-4 last:pr-0 font-medium">Last used</th>
                  </tr>
                </thead>
                <tbody>
                  {tokens.data.items.map((token) => (
                    <tr key={token.id} className="border-b">
                      <td className="py-2 pr-4 last:pr-0 font-medium">{token.label}</td>
                      <td className="py-2 pr-4 last:pr-0">{formatTime(token.created_at)}</td>
                      <td className="py-2 pr-4 last:pr-0">{formatTime(token.last_used_at)}</td>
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
              <h2>New worker token</h2>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="grid gap-4">
              <Field label="Label" hint="Which machines will use it, such as “home lab”.">
                {(id) => <Input id={id} name="label" required maxLength={100} />}
              </Field>
              <FormError error={mutation.error} />
              <Button type="submit" disabled={mutation.isPending}>
                Create token
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
